import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/download_service.dart';
import '../../services/voice_agent_api.dart';
import 'voice_common.dart';

/// A file chosen to attach, not yet uploaded.
typedef PickedFile = (String name, Uint8List bytes);

/// Lets the user choose Excel, Word, PDF or photo files. Files over the size limit are left out
/// with a message. Returns null if nothing was chosen.
Future<List<PickedFile>?> pickTicketFiles(BuildContext context) async {
  final r = await FilePicker.platform.pickFiles(
    type: FileType.custom,
    allowedExtensions: kAttachmentExtensions,
    allowMultiple: true,
    withData: true,
  );
  if (r == null || r.files.isEmpty) return null;
  final ok = <PickedFile>[];
  final tooBig = <String>[];
  final wrong = <String>[];
  for (final f in r.files) {
    final bytes = f.bytes;
    if (bytes == null) continue;
    final ext = (f.extension ?? '').toLowerCase();
    if (!kAttachmentExtensions.contains(ext)) {
      wrong.add(f.name);
    } else if (bytes.length > kMaxAttachmentMb * 1024 * 1024) {
      tooBig.add(f.name);
    } else {
      ok.add((f.name, bytes));
    }
  }
  if (context.mounted && (tooBig.isNotEmpty || wrong.isNotEmpty)) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text([
        if (tooBig.isNotEmpty) '${tooBig.join(', ')}: bigger than $kMaxAttachmentMb MB.',
        if (wrong.isNotEmpty) '${wrong.join(', ')}: attach Excel, Word, PDF or a photo.',
      ].join(' ')),
    ));
  }
  return ok.isEmpty ? null : ok;
}

String fmtFileSize(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(0)} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
}

/// An icon in the file type's colour: green for Excel, blue for Word, red for PDF.
class FileTypeIcon extends StatelessWidget {
  final String name;
  final double size;
  const FileTypeIcon(this.name, {super.key, this.size = 30});

  @override
  Widget build(BuildContext context) {
    final ext = name.contains('.') ? name.split('.').last.toLowerCase() : '';
    final (IconData icon, Color color) = switch (ext) {
      'xls' || 'xlsx' || 'csv' => (Icons.table_chart_outlined, const Color(0xFF1E7B34)),
      'doc' || 'docx' => (Icons.description_outlined, const Color(0xFF2B579A)),
      'pdf' => (Icons.picture_as_pdf_outlined, const Color(0xFFB42318)),
      'jpg' || 'jpeg' || 'png' => (Icons.image_outlined, const Color(0xFF6941C6)),
      _ => (Icons.insert_drive_file_outlined, Colors.grey.shade700),
    };
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(color: color.withValues(alpha: 0.1), borderRadius: BorderRadius.circular(size * 0.22)),
      child: Icon(icon, size: size * 0.6, color: color),
    );
  }
}

/// Files waiting to be attached when the ticket is made (the review dialog): a chip each, and
/// "Attach files".
class PendingFiles extends StatelessWidget {
  final List<PickedFile> files;
  final bool busy;
  final VoidCallback onAdd;
  final ValueChanged<int> onRemove;
  const PendingFiles({super.key, required this.files, required this.busy, required this.onAdd, required this.onRemove});

  @override
  Widget build(BuildContext context) {
    return Wrap(spacing: 6, runSpacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
      for (var i = 0; i < files.length; i++)
        InputChip(
          avatar: FileTypeIcon(files[i].$1, size: 20),
          label: Text('${files[i].$1}  ·  ${fmtFileSize(files[i].$2.length)}',
              style: const TextStyle(fontSize: 12), overflow: TextOverflow.ellipsis),
          visualDensity: VisualDensity.compact,
          backgroundColor: Colors.grey.shade50,
          side: BorderSide(color: Colors.grey.shade300),
          onDeleted: busy ? null : () => onRemove(i),
          deleteButtonTooltipMessage: 'Remove',
        ),
      TextButton.icon(
        onPressed: busy ? null : onAdd,
        style: TextButton.styleFrom(visualDensity: VisualDensity.compact, padding: const EdgeInsets.symmetric(horizontal: 6)),
        icon: const Icon(Icons.attach_file_rounded, size: 18),
        label: Text(files.isEmpty ? 'Attach files' : 'Add more', style: const TextStyle(fontSize: 13)),
      ),
    ]);
  }
}

/// The Attachments section of a ticket: each file with Open (PDF, photos), Download and Remove,
/// and + to attach more.
class TicketAttachments extends StatelessWidget {
  final Ticket ticket;
  final bool busy;
  final Future<void> Function(List<PickedFile>) onAdd;
  final Future<void> Function(TicketFile) onRemove;
  final ValueChanged<String> onError;
  const TicketAttachments({
    super.key,
    required this.ticket,
    required this.busy,
    required this.onAdd,
    required this.onRemove,
    required this.onError,
  });

  Future<void> _download(TicketFile f) async {
    try {
      final bytes = await VoiceAgentApi.fileBytes(ticket.id, f.id);
      downloadFileOnWeb(bytes, f.name, mime: f.contentType ?? 'application/octet-stream');
    } catch (e) {
      onError(friendlyError(e));
    }
  }

  Future<void> _open(TicketFile f) async {
    try {
      await openInNewTab(() => VoiceAgentApi.fileBytes(ticket.id, f.id), f.contentType ?? 'application/octet-stream');
    } catch (e) {
      onError(friendlyError(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final files = ticket.attachments;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        const Text('Attachments', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kInk)),
        if (files.isNotEmpty) ...[
          const SizedBox(width: 6),
          Text('${files.length}', style: TextStyle(fontSize: 13, color: Colors.grey.shade600)),
        ],
        const Spacer(),
        IconButton(
          tooltip: 'Attach files',
          icon: const Icon(Icons.add, size: 20),
          onPressed: busy
              ? null
              : () async {
                  final picked = await pickTicketFiles(context);
                  if (picked != null) await onAdd(picked);
                },
        ),
      ]),
      if (files.isEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 2),
          child: Text('Add drawings, BOQs, reports or site photos with the + button (Excel, Word, PDF, JPG, PNG).',
              style: TextStyle(fontSize: 13, color: Colors.grey.shade500)),
        )
      else
        Container(
          decoration: BoxDecoration(borderRadius: BorderRadius.circular(8), border: Border.all(color: Colors.grey.shade300)),
          child: Column(children: [
            for (var i = 0; i < files.length; i++)
              Container(
                decoration: BoxDecoration(
                  border: i == files.length - 1 ? null : Border(bottom: BorderSide(color: Colors.grey.shade200)),
                ),
                child: ListTile(
                  dense: true,
                  leading: FileTypeIcon(files[i].name),
                  title: Text(files[i].name, maxLines: 1, overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: kInk)),
                  subtitle: Text(
                    [
                      fmtFileSize(files[i].size),
                      if (files[i].uploadedBy != null) files[i].uploadedBy!,
                      if (files[i].createdAt != null) fmtWhen(files[i].createdAt!),
                    ].join('  ·  '),
                    style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                  ),
                  onTap: () => files[i].isImage || files[i].isPdf ? _open(files[i]) : _download(files[i]),
                  trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                    if (files[i].isImage || files[i].isPdf)
                      IconButton(
                        tooltip: 'Open',
                        icon: const Icon(Icons.open_in_new_rounded, size: 19),
                        onPressed: () => _open(files[i]),
                      ),
                    IconButton(
                      tooltip: 'Download',
                      icon: const Icon(Icons.download_rounded, size: 19),
                      onPressed: () => _download(files[i]),
                    ),
                    if (files[i].canRemove)
                      IconButton(
                        tooltip: 'Remove',
                        icon: Icon(Icons.delete_outline_rounded, size: 19, color: Colors.grey.shade600),
                        onPressed: busy ? null : () => _confirmRemove(context, files[i]),
                      ),
                  ]),
                ),
              ),
          ]),
        ),
    ]);
  }

  Future<void> _confirmRemove(BuildContext context, TicketFile f) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove this file?'),
        content: Text('${f.name} will be removed from ${ticket.key}.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFB42318)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (ok == true) await onRemove(f);
  }
}
