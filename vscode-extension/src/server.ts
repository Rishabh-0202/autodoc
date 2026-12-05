/** Starts, watches and stops the local `autodoc serve` process. */
import { ChildProcess, spawn } from "child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";
import { AutoDocClient } from "./client";

const STARTUP_TIMEOUT_MS = 180_000; // imports + model load can take a while on a laptop

/** Raised when the autodoc executable can't be found; the UI offers a folder picker for it. */
export class ServerNotFoundError extends Error {
    constructor(message: string) {
        super(message);
        this.name = "ServerNotFoundError";
    }
}

/** Path of the autodoc executable inside an AutoDoc folder's .venv. */
export function venvExecutable(folder: string): string {
    return process.platform === "win32"
        ? path.join(folder, ".venv", "Scripts", "autodoc.exe")
        : path.join(folder, ".venv", "bin", "autodoc");
}

/** True when the user hasn't told us where AutoDoc is installed. */
export function isUnconfigured(config: vscode.WorkspaceConfiguration): boolean {
    return !(config.get<string>("serverDirectory") ?? "").trim() && !(config.get<string>("serverCommand") ?? "").trim();
}

export interface ServerLaunch {
    command: string;
    cwd: string;
}

/** Work out which `autodoc` executable to run and from which folder. */
export function resolveLaunch(config: vscode.WorkspaceConfiguration): ServerLaunch {
    let command = (config.get<string>("serverCommand") ?? "").trim();
    let cwd = (config.get<string>("serverDirectory") ?? "").trim();

    if (!command && cwd) {
        const exe = venvExecutable(cwd);
        if (fs.existsSync(exe)) command = exe;
    }
    if (!command) command = "autodoc";

    if (!cwd) {
        // .../<project>/.venv/Scripts/autodoc.exe -> run from <project>, where .env, models/ and data/ live
        const venv = command.split(/[\\/]\.venv[\\/]/);
        if (path.isAbsolute(command) && venv.length > 1) {
            cwd = venv[0];
        } else {
            cwd = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? os.homedir();
        }
    }
    return { command, cwd };
}

export class ServerManager implements vscode.Disposable {
    private proc?: ChildProcess;
    private starting?: Promise<void>;

    constructor(
        private readonly output: vscode.OutputChannel,
        private readonly client: AutoDocClient,
        private readonly onChange: () => void,
    ) {}

    /** True if we launched the server and it is still running. */
    get ownsProcess(): boolean {
        return !!this.proc && this.proc.exitCode === null && !this.proc.killed;
    }

    async isUp(): Promise<boolean> {
        try {
            await this.client.health(2000);
            return true;
        } catch {
            return false;
        }
    }

    /** Make sure a server is reachable, starting one if allowed. Returns false if none is available. */
    async ensureRunning(): Promise<boolean> {
        if (await this.isUp()) return true;
        const autoStart = vscode.workspace.getConfiguration("autodoc").get<boolean>("autoStartServer", true);
        if (!autoStart) return false;
        await this.start();
        return true;
    }

    start(): Promise<void> {
        if (!this.starting) {
            this.starting = this.doStart().finally(() => {
                this.starting = undefined;
                this.onChange();
            });
        }
        return this.starting;
    }

    private async doStart(): Promise<void> {
        if (await this.isUp()) {
            this.output.appendLine(`AutoDoc server already running at ${this.client.url}`);
            return;
        }

        const config = vscode.workspace.getConfiguration("autodoc");
        const { command, cwd } = resolveLaunch(config);
        let url: URL;
        try {
            url = new URL(this.client.url);
        } catch {
            throw new Error(`Invalid autodoc.serverUrl: ${this.client.url}`);
        }
        const host = url.hostname === "localhost" ? "127.0.0.1" : url.hostname;
        const port = url.port || (url.protocol === "https:" ? "443" : "80");
        const args = ["serve", "--host", host, "--port", port];

        this.output.appendLine(`Starting: ${command} ${args.join(" ")}  (in ${cwd})`);
        const proc = spawn(command, args, {
            cwd,
            env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" },
            windowsHide: true,
        });
        this.proc = proc;

        let exited = false;
        let spawnError: Error | undefined;
        proc.stdout?.on("data", (d: Buffer) => this.output.append(d.toString()));
        proc.stderr?.on("data", (d: Buffer) => this.output.append(d.toString()));
        proc.on("error", (err) => {
            spawnError = err;
            this.output.appendLine(`Failed to start AutoDoc: ${err.message}`);
        });
        proc.on("exit", (code) => {
            exited = true;
            this.output.appendLine(`AutoDoc server exited (code ${code ?? "?"})`);
            if (this.proc === proc) this.proc = undefined;
            this.onChange();
        });

        await vscode.window.withProgress(
            { location: vscode.ProgressLocation.Notification, title: "AutoDoc: starting server (loading model)…" },
            async () => {
                const deadline = Date.now() + STARTUP_TIMEOUT_MS;
                while (Date.now() < deadline) {
                    if (spawnError) {
                        throw new ServerNotFoundError(
                            `Could not find the AutoDoc server ("${command}"). ` +
                            "Choose your AutoDoc folder (the one containing .venv and models) so the extension can start it.",
                        );
                    }
                    if (exited) {
                        throw new Error('The AutoDoc server stopped while starting. See "Output → AutoDoc" for details.');
                    }
                    if (await this.isUp()) return;
                    await new Promise((r) => setTimeout(r, 1000));
                }
                throw new Error('The AutoDoc server did not become ready in time. See "Output → AutoDoc".');
            },
        );
        this.output.appendLine(`AutoDoc server ready at ${this.client.url}`);
    }

    stop(): boolean {
        if (!this.ownsProcess) return false;
        this.output.appendLine("Stopping AutoDoc server…");
        this.proc?.kill();
        this.proc = undefined;
        this.onChange();
        return true;
    }

    dispose(): void {
        this.stop();
    }
}
