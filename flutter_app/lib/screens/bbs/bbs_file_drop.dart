import 'dart:js_interop';

import 'package:file_picker/file_picker.dart';
import 'package:web/web.dart' as web;

/// Files dragged from the desktop and dropped anywhere on the page (web only).
///
/// Attach while the Drawings tab is showing; detach on dispose so other screens keep the
/// browser's default behaviour.
class WindowFileDrop {
  final void Function(bool over) onHover;
  final void Function(List<PlatformFile> files) onFiles;
  WindowFileDrop({required this.onHover, required this.onFiles});

  late final JSFunction _over = ((web.DragEvent e) {
    e.preventDefault();
    onHover(true);
  }).toJS;
  late final JSFunction _leave = ((web.DragEvent e) {
    if (e.relatedTarget == null) onHover(false); // left the window
  }).toJS;
  late final JSFunction _drop = ((web.DragEvent e) {
    e.preventDefault();
    onHover(false);
    _read(e);
  }).toJS;

  void attach() {
    web.window.addEventListener('dragover', _over);
    web.window.addEventListener('dragleave', _leave);
    web.window.addEventListener('drop', _drop);
  }

  void detach() {
    web.window.removeEventListener('dragover', _over);
    web.window.removeEventListener('dragleave', _leave);
    web.window.removeEventListener('drop', _drop);
  }

  Future<void> _read(web.DragEvent e) async {
    final list = e.dataTransfer?.files;
    if (list == null || list.length == 0) return;
    final out = <PlatformFile>[];
    for (var i = 0; i < list.length; i++) {
      final f = list.item(i);
      if (f == null) continue;
      final buf = await f.arrayBuffer().toDart;
      out.add(PlatformFile(name: f.name, size: f.size, bytes: buf.toDart.asUint8List()));
    }
    if (out.isNotEmpty) onFiles(out);
  }
}
