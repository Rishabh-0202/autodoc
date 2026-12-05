/** The AutoDoc chat sidebar (a webview view). All network calls happen here, in the extension host. */
import * as vscode from "vscode";
import { AutoDocClient, AutoDocError, QueryOptions, Source } from "./client";
import { ServerManager, ServerNotFoundError } from "./server";

const MAX_SOURCE_CHARS = 4000;

interface AskFilters {
    language?: string;
    chunkType?: string;
}

/** A file the question is about (the open editor, or the file passed to Explain File). */
export interface FileScope {
    path: string;
    relPath: string;
    content: string;
}

const MAX_INLINE_FILE_CHARS = 2800; // keeps the question under the API's 4000-character limit

// "explain this file", "what does the current module do", "summarize this code" ...
const REFERS_TO_OPEN_FILE = /\b(this|current|open(ed)?|the active)\s+(file|module|script|code|class|component|page)\b/i;

/** The open editor as a FileScope, if the question refers to it. */
export function scopeFromActiveEditor(question: string): FileScope | undefined {
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.document.uri.scheme !== "file" || !REFERS_TO_OPEN_FILE.test(question)) return undefined;
    return {
        path: editor.document.uri.fsPath,
        relPath: vscode.workspace.asRelativePath(editor.document.uri),
        content: editor.document.getText(),
    };
}

export class ChatViewProvider implements vscode.WebviewViewProvider {
    static readonly viewType = "autodoc.chat";

    private view?: vscode.WebviewView;
    private ready = false;
    private queued: Array<{ question: string; display?: string; scope?: FileScope }> = [];
    private abort?: AbortController;

    constructor(
        private readonly extensionUri: vscode.Uri,
        private readonly client: AutoDocClient,
        private readonly server: ServerManager,
        private readonly onStatusChange: () => void,
    ) {}

    resolveWebviewView(view: vscode.WebviewView): void {
        this.view = view;
        this.ready = false;
        const media = vscode.Uri.joinPath(this.extensionUri, "media");
        view.webview.options = { enableScripts: true, localResourceRoots: [media] };
        view.webview.html = this.html(view.webview, media);

        view.webview.onDidReceiveMessage(async (msg) => {
            switch (msg?.type) {
                case "ready":
                    this.ready = true;
                    for (const q of this.queued.splice(0)) void this.ask(q.question, q.display, {}, q.scope);
                    break;
                case "ask":
                    if (typeof msg.text === "string" && msg.text.trim()) {
                        const text = msg.text.trim();
                        void this.ask(text, undefined, { language: msg.language, chunkType: msg.chunkType }, scopeFromActiveEditor(text));
                    }
                    break;
                case "cancel":
                    this.abort?.abort();
                    break;
                case "openSource":
                    await openSource(msg.file, msg.start, msg.end);
                    break;
                case "command":
                    if (typeof msg.command === "string" && msg.command.startsWith("autodoc.")) {
                        await vscode.commands.executeCommand(msg.command);
                    }
                    break;
            }
        });
        view.onDidDispose(() => {
            this.view = undefined;
            this.ready = false;
        });
    }

    clear(): void {
        this.post({ type: "clear" });
    }

    /** Ask a question. `display` is what the chat shows as the user's message (defaults to the question). */
    async ask(question: string, display?: string, filters: AskFilters = {}, scope?: FileScope): Promise<void> {
        if (!this.view || !this.ready) {
            this.queued.push({ question, display, scope });
            await vscode.commands.executeCommand(`${ChatViewProvider.viewType}.focus`);
            return;
        }
        this.view.show?.(true);
        if (this.abort) {
            vscode.window.showWarningMessage("AutoDoc is still answering the previous question.");
            return;
        }

        const abort = new AbortController();
        this.abort = abort;
        this.post({ type: "user", text: display ?? question, about: scope?.relPath });
        this.post({ type: "start" });

        const config = vscode.workspace.getConfiguration("autodoc");
        const opts: QueryOptions = {
            topK: config.get<number>("topK", 5),
            maxTokens: config.get<number>("maxTokens", 0) || undefined,
            temperature: config.get<number | null>("temperature", null),
            filterLanguage: filters.language || undefined,
            filterType: filters.chunkType || undefined,
        };

        try {
            if (!(await this.server.ensureRunning())) {
                throw new AutoDocError(
                    `AutoDoc isn't running at ${this.client.url}. Run "AutoDoc: Start Server" or enable "autodoc.autoStartServer".`,
                );
            }
            this.onStatusChange();

            let prompt = question;
            let sources;
            if (scope) {
                // Prefer the indexed chunks of that file; fall back to sending its text if it isn't indexed.
                prompt = `${question}\n\n(The question is about the file ${scope.relPath}.)`;
                const fileOpts = { ...opts, filterFile: scope.path, topK: Math.max(opts.topK ?? 5, 8) };
                sources = await this.client.retrieve(prompt, fileOpts, abort.signal);
                if (sources.length) {
                    Object.assign(opts, fileOpts);
                } else {
                    prompt = inlineFilePrompt(question, scope);
                    sources = await this.client.retrieve(prompt, opts, abort.signal);
                }
            } else {
                sources = await this.client.retrieve(prompt, opts, abort.signal);
            }
            // Sources first, so they are visible while the (slow) answer streams in.
            this.post({ type: "sources", sources: sources.map(toView) });
            await this.client.queryStream(prompt, opts, (text) => this.post({ type: "token", text }), abort.signal);
            this.post({ type: "done" });
        } catch (err) {
            const cancelled = abort.signal.aborted;
            const setup = err instanceof ServerNotFoundError
                ? { command: "autodoc.chooseServerDirectory", commandLabel: "Choose AutoDoc folder…" }
                : {};
            this.post({ type: cancelled ? "cancelled" : "error", text: errorMessage(err), ...setup });
        } finally {
            this.abort = undefined;
        }
    }

    private post(message: unknown): void {
        void this.view?.webview.postMessage(message);
    }

    private html(webview: vscode.Webview, media: vscode.Uri): string {
        const nonce = makeNonce();
        const script = webview.asWebviewUri(vscode.Uri.joinPath(media, "chat.js"));
        const style = webview.asWebviewUri(vscode.Uri.joinPath(media, "chat.css"));
        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link href="${style}" rel="stylesheet">
<title>AutoDoc</title>
</head>
<body>
<div id="messages" aria-live="polite">
  <div class="welcome" id="welcome">
    <p><strong>Ask anything about this codebase.</strong></p>
    <p>Answers come from a local model using code retrieved from your index. Nothing leaves your machine.</p>
    <p><a href="#" data-command="autodoc.indexWorkspace">Index this workspace</a> first, then ask, or select code and choose <em>AutoDoc: Explain Selection</em>.</p>
  </div>
</div>
<div id="composer">
  <div class="filters">
    <select id="language" title="Filter by language">
      <option value="">All languages</option>
      <option value="python">Python</option>
      <option value="javascript">JavaScript</option>
      <option value="typescript">TypeScript</option>
      <option value="tsx">TSX</option>
      <option value="rust">Rust</option>
      <option value="go">Go</option>
    </select>
    <select id="chunkType" title="Filter by chunk type">
      <option value="">All types</option>
      <option value="function">Functions</option>
      <option value="class">Classes</option>
      <option value="method">Methods</option>
      <option value="module">Modules</option>
    </select>
  </div>
  <textarea id="input" rows="3" placeholder="Ask about your code… (Enter to send, Shift+Enter for a new line)"></textarea>
  <div class="actions">
    <button id="stop" class="secondary" hidden>Stop</button>
    <button id="send">Ask</button>
  </div>
</div>
<script nonce="${nonce}" src="${script}"></script>
</body>
</html>`;
    }
}

function inlineFilePrompt(question: string, scope: FileScope): string {
    let content = scope.content;
    if (content.length > MAX_INLINE_FILE_CHARS) content = `${content.slice(0, MAX_INLINE_FILE_CHARS)}\n… (truncated)`;
    return `${question}\n\nThe file is ${scope.relPath}:\n\`\`\`\n${content}\n\`\`\``;
}

function toView(s: Source) {
    const content = s.content.length > MAX_SOURCE_CHARS ? `${s.content.slice(0, MAX_SOURCE_CHARS)}\n…` : s.content;
    return {
        file: s.metadata.file_path ?? "",
        relPath: s.metadata.file_path ? vscode.workspace.asRelativePath(s.metadata.file_path) : "unknown",
        name: s.metadata.name ?? "",
        type: s.metadata.chunk_type ?? "",
        language: s.metadata.language ?? "",
        start: s.metadata.start_line ?? 1,
        end: s.metadata.end_line ?? s.metadata.start_line ?? 1,
        score: 1 - s.distance,
        content,
    };
}

async function openSource(file: unknown, start: unknown, end: unknown): Promise<void> {
    if (typeof file !== "string" || !file) return;
    try {
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(file));
        const first = Math.max(0, Number(start) - 1 || 0);
        const last = Math.max(first, Number(end) - 1 || first);
        const range = new vscode.Range(first, 0, last, 0);
        const editor = await vscode.window.showTextDocument(doc, { preview: true, selection: new vscode.Range(first, 0, first, 0) });
        editor.revealRange(range, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
    } catch (err) {
        vscode.window.showErrorMessage(`AutoDoc: cannot open ${file}: ${errorMessage(err)}`);
    }
}

export function errorMessage(err: unknown): string {
    return err instanceof Error ? err.message : String(err);
}

function makeNonce(): string {
    const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
    let out = "";
    for (let i = 0; i < 32; i++) out += chars.charAt(Math.floor(Math.random() * chars.length));
    return out;
}
