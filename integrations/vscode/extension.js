const fs = require('node:fs');
const path = require('node:path');

function topic(editor, diagnostics) {
  if (!editor || editor.document.languageId !== 'rust' ||
      editor.document.uri.scheme !== 'file') return 'idle';
  const pos = editor.selection.active;
  for (const item of diagnostics) {
    const code = item.code?.value ?? item.code;
    if (item.range.contains(pos) && ['E0382', 'E0502'].includes(code)) return code;
  }
  const line = editor.document.lineAt(pos.line).text;
  if (/\b(Tree|Node|BST|BinaryTree)\b/i.test(line)) return 'trees';
  if (line.includes('&')) return 'borrowing';
  return 'rust';
}

function activate(context) {
  const vscode = require('vscode');
  const dir = process.env.XDG_RUNTIME_DIR;
  if (!dir || !path.isAbsolute(dir) || process.platform !== 'linux') return;
  const file = path.join(dir, 'solus-reference');
  const tmp = file + '.' + process.pid;
  function publish() {
    if (!vscode.window.state.focused) return;
    const editor = vscode.window.activeTextEditor;
    const value = topic(editor, editor?.document.languageId === 'rust'
      ? vscode.languages.getDiagnostics(editor.document.uri) : []);
    try {
      fs.writeFileSync(tmp, value, {flag:'wx', mode:0o600});
      fs.renameSync(tmp, file);
    } catch (_) { /* Missing runtime directory or failed write: token expires. */ }
  }
  let pending;
  function update() {
    clearTimeout(pending);
    pending = setTimeout(publish, 350);
  }
  const timer = setInterval(publish, 3000);
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(update),
    vscode.window.onDidChangeTextEditorSelection(update),
    vscode.window.onDidChangeWindowState(update),
    vscode.languages.onDidChangeDiagnostics(update),
    {dispose() { clearInterval(timer); clearTimeout(pending); }}
  );
  publish();
}
module.exports = {activate, topic};
