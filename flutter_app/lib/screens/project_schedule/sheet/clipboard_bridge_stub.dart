const bool available = false;

void Function() listenClipboard({
  required bool Function(String text) onPaste,
  required String? Function({required bool cut}) onCopy,
}) => () {};
