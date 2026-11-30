/// Browser copy / cut / paste events, so Ctrl+V can paste Excel cells into the grid.
///
/// Flutter's Clipboard.getData asks the browser for permission on every paste; the
/// document's paste event carries the text with no prompt.
library;

import 'clipboard_bridge_stub.dart' if (dart.library.js_interop) 'clipboard_bridge_web.dart' as impl;

/// Each callback returns true when the grid took the event.
typedef PasteHandler = bool Function(String text);
typedef CopyHandler = String? Function({required bool cut});

/// Returns a function that stops listening.
void Function() listenClipboard({required PasteHandler onPaste, required CopyHandler onCopy}) =>
    impl.listenClipboard(onPaste: onPaste, onCopy: onCopy);

/// True when the browser delivers paste events (web); elsewhere the grid reads the clipboard.
const bool clipboardEventsAvailable = impl.available;
