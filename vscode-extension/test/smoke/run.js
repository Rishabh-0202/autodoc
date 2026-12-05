const path = require("path");
const os = require("os");
const fs = require("fs");
const { runTests } = require("@vscode/test-electron");

(async () => {
    const exe = path.join(process.env.LOCALAPPDATA, "Programs", "Microsoft VS Code", "Code.exe");
    const userData = fs.mkdtempSync(path.join(os.tmpdir(), "autodoc-smoke-"));
    try {
        await runTests({
            vscodeExecutablePath: exe,
            extensionDevelopmentPath: path.resolve(__dirname, "../.."),
            extensionTestsPath: path.resolve(__dirname, "index.js"),
            launchArgs: ["--disable-extensions", "--user-data-dir", userData, "--new-window"],
        });
    } catch (err) {
        console.error("SMOKE FAILED", err);
        process.exit(1);
    }
})();
