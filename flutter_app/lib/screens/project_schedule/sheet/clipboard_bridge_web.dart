import 'dart:js_interop';

import 'package:web/web.dart' as web;

const bool available = true;

void Function() listenClipboard({
  required bool Function(String text) onPaste,
  required String? Function({required bool cut}) onCopy,
}) {
  final paste = ((web.ClipboardEvent e) {
    final text = e.clipboardData?.getData('text/plain');
    if (text != null && onPaste(text)) e.preventDefault();
  }).toJS;
  JSFunction copyOrCut(bool cut) => ((web.ClipboardEvent e) {
    final text = onCopy(cut: cut);
    if (text == null) return;
    e.clipboardData?.setData('text/plain', text);
    e.preventDefault();
  }).toJS;
  final copy = copyOrCut(false);
  final cut = copyOrCut(true);
  web.document.addEventListener('paste', paste);
  web.document.addEventListener('copy', copy);
  web.document.addEventListener('cut', cut);
  return () {
    web.document.removeEventListener('paste', paste);
    web.document.removeEventListener('copy', copy);
    web.document.removeEventListener('cut', cut);
  };
}
