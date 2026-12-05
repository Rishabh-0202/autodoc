import * as vscode from "vscode";
import * as fs from "fs";
import * as path from "path";
import { ChatViewProvider, FileScope, errorMessage } from "./chatView";
import { AutoDocClient } from "./client";
import { ServerManager, ServerNotFoundError, isUnconfigured, venvExecutable } from "./server";

const MAX_SELECTION_CHARS = 3000; // the API accepts questions up to 4000 characters

export function activate(context: vscode.ExtensionContext): void {
    const output = vscode.window.createOutputChannel("AutoDoc");
    const config = () => vscode.workspace.getConfiguration("autodoc");
    const client = new AutoDocClient(config().get<string>("serverUrl", "http://127.0.0.1:8000"));

    const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
    status.command = "autodoc.showMenu";

    const fileScope = (document: vscode.TextDocument): FileScope => ({
        path: document.uri.fsPath,
        relPath: vscode.workspace.asRelativePath(document.uri),
        content: document.getText(),
    });

    const explainFile = async (uri?: vscode.Uri) => {
        const target = uri instanceof vscode.Uri ? uri : vscode.window.activeTextEditor?.document.uri;
        if (!target || target.scheme !== "file") {
            vscode.window.showInformationMessage("Open a file first, then run AutoDoc: Explain Current File.");
            return;
        }
        const document = await vscode.workspace.openTextDocument(target);
        const scope = fileScope(document);
        const question =
            `Explain what the file ${scope.relPath} does: its purpose, its main functions and classes, ` +
            "and how it fits into the rest of the project.";
        await chat.ask(question, `Explain ${scope.relPath}`, {}, scope);
    };
    status.show();

    let refreshing = false;
    const refreshStatus = async () => {
        if (refreshing) return;
        refreshing = true;
        try {
            const stats = await client.stats();
            if (!stats.model_loaded) {
                status.text = "$(warning) AutoDoc: no model";
                status.tooltip = `Server is up but the model is not loaded (check MODEL_PATH).\n${stats.indexed_chunks} chunks indexed.`;
            } else {
                status.text = `$(book) AutoDoc: ${stats.indexed_chunks.toLocaleString()} chunks`;
                status.tooltip = `AutoDoc is ready at ${client.url}\n${stats.indexed_chunks} chunks indexed`;
            }
        } catch {
            if (isUnconfigured(config())) {
                status.text = "$(gear) AutoDoc: set up";
                status.tooltip = "Click to choose your AutoDoc folder (the one containing .venv and models).";
            } else {
                status.text = "$(circle-slash) AutoDoc: offline";
                status.tooltip = `AutoDoc server not reachable at ${client.url}. Click for options.`;
            }
        } finally {
            refreshing = false;
        }
    };

    const server = new ServerManager(output, client, () => void refreshStatus());
    const chat = new ChatViewProvider(context.extensionUri, client, server, () => void refreshStatus());

    context.subscriptions.push(
        output,
        status,
        server,
        vscode.window.registerWebviewViewProvider(ChatViewProvider.viewType, chat, {
            webviewOptions: { retainContextWhenHidden: true },
        }),

        vscode.commands.registerCommand("autodoc.ask", async () => {
            const question = await vscode.window.showInputBox({
                prompt: "Ask AutoDoc about your codebase",
                placeHolder: "e.g. How are API requests authenticated?",
            });
            if (question?.trim()) await chat.ask(question.trim());
        }),

        vscode.commands.registerCommand("autodoc.explainSelection", async () => {
            const editor = vscode.window.activeTextEditor;
            if (!editor) {
                vscode.window.showInformationMessage("Open a file and select some code first.");
                return;
            }
            if (editor.selection.isEmpty) {
                await explainFile(editor.document.uri); // nothing selected: explain the whole file
                return;
            }
            const { selection, document } = editor;
            let code = document.getText(selection);
            if (code.length > MAX_SELECTION_CHARS) code = `${code.slice(0, MAX_SELECTION_CHARS)}\n… (truncated)`;
            const rel = vscode.workspace.asRelativePath(document.uri);
            const lines = `${selection.start.line + 1}-${selection.end.line + 1}`;
            const question =
                `Explain what this ${document.languageId} code from ${rel} (lines ${lines}) does ` +
                `and how it fits into the rest of the codebase:\n\n\`\`\`${document.languageId}\n${code}\n\`\`\``;
            await chat.ask(question, `Explain ${rel}:${lines}`);
        }),

        vscode.commands.registerCommand("autodoc.explainFile", (uri?: vscode.Uri) => explainFile(uri)),

        vscode.commands.registerCommand("autodoc.chooseServerDirectory", async () => {
            const picked = await vscode.window.showOpenDialog({
                canSelectFolders: true,
                canSelectFiles: false,
                canSelectMany: false,
                openLabel: "Use this AutoDoc folder",
                title: "Choose your AutoDoc folder (it contains .venv, models and .env)",
            });
            const folder = picked?.[0]?.fsPath;
            if (!folder) return;
            if (!fs.existsSync(venvExecutable(folder))) {
                const missing = path.relative(folder, venvExecutable(folder));
                vscode.window.showErrorMessage(
                    `That folder has no ${missing}. Pick the AutoDoc project folder after creating its .venv ` +
                    '(pip install -e ".[dev]").',
                );
                return;
            }
            await config().update("serverDirectory", folder, vscode.ConfigurationTarget.Global);
            vscode.window.showInformationMessage(`AutoDoc will start its server from ${folder}.`);
            void refreshStatus();
        }),

        vscode.commands.registerCommand("autodoc.indexWorkspace", () => indexWorkspace(false)),
        vscode.commands.registerCommand("autodoc.reindexWorkspace", async () => {
            const ok = await vscode.window.showWarningMessage(
                "Re-index from scratch? This deletes everything AutoDoc has indexed (all projects), then indexes this workspace.",
                { modal: true },
                "Re-index",
            );
            if (ok === "Re-index") await indexWorkspace(true);
        }),

        vscode.commands.registerCommand("autodoc.startServer", async () => {
            try {
                await server.start();
                vscode.window.showInformationMessage(`AutoDoc server is running at ${client.url}.`);
            } catch (err) {
                showError(err, output);
            }
        }),

        vscode.commands.registerCommand("autodoc.stopServer", () => {
            if (!server.stop()) {
                vscode.window.showInformationMessage(
                    "AutoDoc didn't start the running server (or none is running), so there is nothing to stop here.",
                );
            }
        }),

        vscode.commands.registerCommand("autodoc.clearChat", () => chat.clear()),

        vscode.commands.registerCommand("autodoc.showMenu", async () => {
            const items: Array<vscode.QuickPickItem & { command: string }> = [
                { label: "$(comment-discussion) Open chat", command: `${ChatViewProvider.viewType}.focus` },
                { label: "$(folder-opened) Choose AutoDoc folder…", command: "autodoc.chooseServerDirectory" },
                { label: "$(database) Index workspace", command: "autodoc.indexWorkspace" },
                { label: "$(play) Start server", command: "autodoc.startServer" },
                { label: "$(debug-stop) Stop server", command: "autodoc.stopServer" },
                { label: "$(output) Show server log", command: "autodoc.showLog" },
                { label: "$(gear) Settings", command: "autodoc.openSettings" },
            ];
            const pick = await vscode.window.showQuickPick(items, { placeHolder: status.tooltip?.toString() });
            if (pick) await vscode.commands.executeCommand(pick.command);
        }),
        vscode.commands.registerCommand("autodoc.showLog", () => output.show()),
        vscode.commands.registerCommand("autodoc.openSettings", () =>
            vscode.commands.executeCommand("workbench.action.openSettings", `@ext:${context.extension.id}`),
        ),

        vscode.workspace.onDidChangeConfiguration((e) => {
            if (e.affectsConfiguration("autodoc.serverUrl")) {
                client.setBaseUrl(config().get<string>("serverUrl", "http://127.0.0.1:8000"));
                void refreshStatus();
            }
        }),
    );

    async function indexWorkspace(force: boolean): Promise<void> {
        const folders = vscode.workspace.workspaceFolders ?? [];
        if (!folders.length) {
            vscode.window.showInformationMessage("Open a folder first, then index it with AutoDoc.");
            return;
        }
        const folder = folders.length === 1
            ? folders[0]
            : await vscode.window.showWorkspaceFolderPick({ placeHolder: "Folder to index" });
        if (!folder) return;

        try {
            if (!(await server.ensureRunning())) {
                vscode.window.showWarningMessage(`AutoDoc isn't running at ${client.url}. Run "AutoDoc: Start Server".`);
                return;
            }
            const result = await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: `AutoDoc: indexing ${folder.name} (parsing, embedding, storing)…`,
                },
                () => client.index(folder.uri.fsPath, force),
            );
            vscode.window.showInformationMessage(`AutoDoc indexed ${result.indexed_chunks} chunks from ${folder.name}.`);
        } catch (err) {
            showError(err, output);
        } finally {
            void refreshStatus();
        }
    }

    void refreshStatus();
}

function showError(err: unknown, output: vscode.OutputChannel): void {
    const message = errorMessage(err);
    output.appendLine(`Error: ${message}`);
    if (err instanceof ServerNotFoundError) {
        void vscode.window.showErrorMessage(`AutoDoc: ${message}`, "Choose AutoDoc Folder…").then((choice) => {
            if (choice) void vscode.commands.executeCommand("autodoc.chooseServerDirectory");
        });
        return;
    }
    void vscode.window.showErrorMessage(`AutoDoc: ${message}`, "Show Log").then((choice) => {
        if (choice) output.show();
    });
}

export function deactivate(): void {
    // ServerManager is disposed through context.subscriptions, which stops a server we started.
}
