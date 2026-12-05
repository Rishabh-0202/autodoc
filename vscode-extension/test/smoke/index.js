// Runs inside a VS Code extension host: activate the extension and check what it contributes.
const assert = require("assert");
const vscode = require("vscode");

exports.run = async function () {
    // Read the ID from package.json so the test keeps working when the publisher changes.
    const pkg = require("../../package.json");
    const ext = vscode.extensions.getExtension(`${pkg.publisher}.${pkg.name}`);
    assert.ok(ext, "extension not found");
    await ext.activate();
    assert.ok(ext.isActive, "extension did not activate");

    const all = await vscode.commands.getCommands(true);
    const expected = [
        "autodoc.ask", "autodoc.explainSelection", "autodoc.indexWorkspace", "autodoc.reindexWorkspace",
        "autodoc.startServer", "autodoc.stopServer", "autodoc.clearChat", "autodoc.showMenu",
        "autodoc.showLog", "autodoc.openSettings", "autodoc.chat.focus",
        "autodoc.explainFile", "autodoc.chooseServerDirectory",
    ];
    const missing = expected.filter((c) => !all.includes(c));
    assert.deepStrictEqual(missing, [], `missing commands: ${missing}`);

    // Opening the chat view must resolve the webview without throwing.
    await vscode.commands.executeCommand("autodoc.chat.focus");
    await new Promise((r) => setTimeout(r, 1500));

    // Explain Selection with no editor should be handled gracefully.
    await vscode.commands.executeCommand("autodoc.explainSelection");

    const cfg = vscode.workspace.getConfiguration("autodoc");
    assert.strictEqual(cfg.get("serverUrl"), "http://127.0.0.1:8000");
    assert.strictEqual(cfg.get("topK"), 5);
    console.log("SMOKE OK: activated, %d commands registered, chat view opened", expected.length);
};
