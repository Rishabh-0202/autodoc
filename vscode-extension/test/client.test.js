// Integration test for the API client against a running AutoDoc server.
// Usage: AUTODOC_URL=http://127.0.0.1:8000 AUTODOC_INDEX_DIR=<folder> npm test
const assert = require("assert");
const { AutoDocClient, AutoDocError } = require("../out/client");

const URL_ = process.env.AUTODOC_URL || "http://127.0.0.1:8000";
const INDEX_DIR = process.env.AUTODOC_INDEX_DIR;

async function main() {
    const client = new AutoDocClient(URL_);

    // unreachable server -> clear error flagged as unreachable
    const dead = new AutoDocClient("http://127.0.0.1:9");
    await assert.rejects(dead.health(1000), (e) => e instanceof AutoDocError && e.unreachable);
    console.log("ok  unreachable server reported");

    assert.deepStrictEqual(await client.health(), { status: "healthy" });
    console.log("ok  health");

    if (INDEX_DIR) {
        const res = await client.index(INDEX_DIR);
        assert.ok(res.indexed_chunks > 0, "indexed nothing");
        console.log(`ok  index (${res.indexed_chunks} chunks)`);
    }

    const stats = await client.stats();
    assert.ok(stats.indexed_chunks > 0);
    console.log(`ok  stats ${JSON.stringify(stats)}`);

    const sources = await client.retrieve("How is the prompt built?", { topK: 3, filterLanguage: "python" });
    assert.strictEqual(sources.length, 3);
    assert.ok(sources.every((s) => s.metadata.language === "python" && s.metadata.start_line >= 1));
    console.log(`ok  retrieve -> ${sources.map((s) => s.metadata.name).join(", ")}`);

    // file-scoped retrieval; VS Code gives a lower-case drive letter on Windows, the server must normalise it
    if (INDEX_DIR) {
        let file = require("path").join(INDEX_DIR, "rag", "pipeline.py");
        if (/^[A-Z]:/.test(file)) file = file[0].toLowerCase() + file.slice(1);
        const scoped = await client.retrieve("What does this file do?", { topK: 8, filterFile: file });
        assert.ok(scoped.length > 0, "file filter returned nothing");
        assert.ok(scoped.every((s) => /pipeline\.py$/.test(s.metadata.file_path)), "file filter leaked other files");
        console.log(`ok  file-scoped retrieve (${scoped.length} chunks from pipeline.py)`);
    }

    // validation errors come back as readable messages
    await assert.rejects(
        client.retrieve("x", { temperature: 5 }).then(() => client.queryStream("x", { temperature: 5 }, () => {})),
        (e) => e instanceof AutoDocError && e.status === 422 && /temperature/.test(e.message),
    );
    console.log("ok  validation error message");

    if (stats.model_loaded) {
        let text = "";
        let chunks = 0;
        const t0 = Date.now();
        await client.queryStream(
            "In one sentence, what does format_chat_prompt do?",
            { topK: 2, maxTokens: 40, temperature: 0 },
            (piece) => { text += piece; chunks++; },
        );
        assert.ok(text.trim().length > 0, "empty answer");
        assert.ok(chunks > 1, "answer was not streamed");
        console.log(`ok  stream (${chunks} chunks, ${((Date.now() - t0) / 1000).toFixed(1)}s): ${text.trim()}`);

        // cancelling mid-stream
        const ac = new AbortController();
        let got = 0;
        await assert.rejects(
            client.queryStream("Describe the whole codebase in detail.", { maxTokens: 200 }, () => {
                if (++got === 3) ac.abort();
            }, ac.signal),
            (e) => e instanceof AutoDocError && e.message === "Cancelled",
        );
        console.log("ok  cancel mid-stream");
    } else {
        console.log("skip streaming tests (model not loaded)");
    }
    console.log("ALL PASSED");
}

main().catch((err) => {
    console.error("FAILED:", err);
    process.exit(1);
});
