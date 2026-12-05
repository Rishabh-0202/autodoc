/**
 * Minimal HTTP client for the AutoDoc API.
 *
 * Uses Node's http module instead of fetch: fetch (undici) aborts requests whose
 * headers take longer than 5 minutes, and indexing a large repository can.
 * This module has no dependency on the VS Code API, so it can be tested with plain Node.
 */
import * as http from "http";
import * as https from "https";

export interface Source {
    id: string;
    content: string;
    distance: number;
    metadata: {
        file_path?: string;
        name?: string;
        chunk_type?: string;
        language?: string;
        start_line?: number;
        end_line?: number;
        signature?: string;
        [key: string]: unknown;
    };
}

export interface Stats {
    indexed_chunks: number;
    embedding_dimension: number;
    model_loaded: boolean;
}

export interface QueryOptions {
    topK?: number;
    filterLanguage?: string;
    filterType?: string;
    /** Absolute path; restricts retrieval to chunks of this file. */
    filterFile?: string;
    temperature?: number | null;
    maxTokens?: number;
}

export class AutoDocError extends Error {
    constructor(message: string, readonly status?: number, readonly unreachable = false) {
        super(message);
        this.name = "AutoDocError";
    }
}

interface RawResponse {
    status: number;
    text: string;
}

export class AutoDocClient {
    constructor(private baseUrl: string) {}

    setBaseUrl(url: string): void {
        this.baseUrl = url;
    }

    get url(): string {
        return this.baseUrl;
    }

    health(timeoutMs = 3000): Promise<{ status: string }> {
        return this.json("GET", "/health", undefined, undefined, timeoutMs);
    }

    stats(): Promise<Stats> {
        return this.json("GET", "/stats");
    }

    index(directory: string, force = false, signal?: AbortSignal): Promise<{ indexed_chunks: number; directory: string }> {
        return this.json("POST", "/index", { directory, force_reindex: force }, signal);
    }

    async retrieve(question: string, opts: QueryOptions = {}, signal?: AbortSignal): Promise<Source[]> {
        const res = await this.json<{ sources: Source[] }>("POST", "/retrieve", this.body(question, opts), signal);
        return res.sources;
    }

    /** Stream an answer; `onToken` receives text pieces as they are generated. */
    async queryStream(
        question: string,
        opts: QueryOptions,
        onToken: (text: string) => void,
        signal?: AbortSignal,
    ): Promise<void> {
        const res = await this.request("POST", "/query", { ...this.body(question, opts), stream: true }, onToken, signal);
        if (res.status < 200 || res.status >= 300) {
            throw new AutoDocError(errorDetail(res), res.status);
        }
    }

    private body(question: string, opts: QueryOptions): Record<string, unknown> {
        const body: Record<string, unknown> = { question };
        if (opts.topK) body.top_k = opts.topK;
        if (opts.filterLanguage) body.filter_language = opts.filterLanguage;
        if (opts.filterType) body.filter_type = opts.filterType;
        if (opts.filterFile) body.filter_dict = { file_path: opts.filterFile };
        if (opts.temperature !== undefined && opts.temperature !== null) body.temperature = opts.temperature;
        if (opts.maxTokens) body.max_tokens = opts.maxTokens;
        return body;
    }

    private async json<T>(
        method: string,
        path: string,
        body?: unknown,
        signal?: AbortSignal,
        timeoutMs?: number,
    ): Promise<T> {
        const res = await this.request(method, path, body, undefined, signal, timeoutMs);
        if (res.status < 200 || res.status >= 300) {
            throw new AutoDocError(errorDetail(res), res.status);
        }
        return JSON.parse(res.text) as T;
    }

    private request(
        method: string,
        path: string,
        body?: unknown,
        onData?: (text: string) => void,
        signal?: AbortSignal,
        timeoutMs?: number,
    ): Promise<RawResponse> {
        return new Promise((resolve, reject) => {
            let url: URL;
            try {
                url = new URL(path, this.baseUrl);
            } catch {
                reject(new AutoDocError(`Invalid AutoDoc server URL: ${this.baseUrl}`));
                return;
            }
            const lib = url.protocol === "https:" ? https : http;
            const payload = body === undefined ? undefined : Buffer.from(JSON.stringify(body), "utf8");
            const headers: Record<string, string | number> = {};
            if (payload) {
                headers["Content-Type"] = "application/json";
                headers["Content-Length"] = payload.length;
            }

            const req = lib.request(url, { method, headers }, (res) => {
                const status = res.statusCode ?? 0;
                const ok = status >= 200 && status < 300;
                let text = "";
                res.setEncoding("utf8"); // decodes multi-byte characters split across chunks
                res.on("data", (chunk: string) => {
                    if (ok && onData) onData(chunk);
                    else text += chunk;
                });
                res.on("end", () => resolve({ status, text }));
                res.on("error", (err) =>
                    reject(new AutoDocError(signal?.aborted ? "Cancelled" : `Connection lost: ${err.message}`)));
                res.on("aborted", () => {
                    if (!signal?.aborted) reject(new AutoDocError("Connection to AutoDoc was interrupted"));
                });
            });

            if (timeoutMs) {
                req.setTimeout(timeoutMs, () => req.destroy(new Error(`timed out after ${timeoutMs} ms`)));
            }
            req.on("error", (err: NodeJS.ErrnoException) => {
                if (signal?.aborted) {
                    reject(new AutoDocError("Cancelled"));
                } else {
                    reject(new AutoDocError(`Cannot reach AutoDoc at ${this.baseUrl} (${err.message})`, undefined, true));
                }
            });
            if (signal) {
                if (signal.aborted) {
                    req.destroy();
                } else {
                    signal.addEventListener("abort", () => req.destroy(), { once: true });
                }
            }
            if (payload) req.write(payload);
            req.end();
        });
    }
}

function errorDetail(res: RawResponse): string {
    try {
        const parsed = JSON.parse(res.text);
        const detail = parsed?.detail;
        if (typeof detail === "string") return detail;
        if (Array.isArray(detail)) {
            // FastAPI validation errors
            return detail.map((d) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; ");
        }
    } catch {
        // not JSON
    }
    return `HTTP ${res.status}${res.text ? `: ${res.text.slice(0, 200)}` : ""}`;
}
