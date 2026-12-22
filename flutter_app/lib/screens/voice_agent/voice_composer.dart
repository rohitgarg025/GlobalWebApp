import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../services/speech_dictation.dart';
import '../../services/voice_agent_api.dart' show friendlyError;
import 'voice_common.dart';

const Duration _kMaxDictation = Duration(minutes: 20);

/// The single input bar: type an update, or tap the mic and talk — your words appear as you
/// speak — then tap the tick to send (or the pencil to fix the text first).
class VoiceComposer extends StatefulWidget {
  final bool busy; // the last update is still being read
  final Future<void> Function(String text) onSendText;
  final Future<void> Function(Dictation dictation) onSendVoice;
  final String? hint; // placeholder text; the update screen's own by default

  const VoiceComposer({
    super.key,
    required this.busy,
    required this.onSendText,
    required this.onSendVoice,
    this.hint,
  });

  @override
  State<VoiceComposer> createState() => _VoiceComposerState();
}

class _VoiceComposerState extends State<VoiceComposer> {
  final _text = TextEditingController();
  final _focus = FocusNode();
  final _speech = SpeechDictation();
  Timer? _ticker;
  bool _sending = false;

  bool get _listening => _speech.isListening;
  bool get _hasText => _text.text.trim().isNotEmpty;
  bool get _locked => widget.busy || _sending;

  @override
  void initState() {
    super.initState();
    _text.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _ticker?.cancel();
    _speech.cancel();
    _text.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _toast(String msg) {
    // the bar is rebuilt when the first message moves it from the middle to the bottom
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  void _startListening() {
    if (_locked) return;
    if (!SpeechDictation.isSupported) {
      _toast('Voice works in Chrome or Edge. You can type your update here.');
      return;
    }
    try {
      _speech.start(
        onChange: () {
          if (mounted) setState(() {});
        },
        onError: (msg) {
          _ticker?.cancel();
          _toast(msg);
        },
      );
    } catch (e) {
      _toast(e.toString().replaceFirst('Exception: ', ''));
      return;
    }
    _ticker = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (!mounted) return;
      setState(() {});
      if (_speech.elapsed >= _kMaxDictation) _finish(send: true);
    });
    setState(() {});
  }

  void _discard() {
    _ticker?.cancel();
    _speech.cancel();
    setState(() {});
  }

  /// Stops listening. [send] sends straight away; otherwise the words go into the box to edit.
  Future<void> _finish({required bool send}) async {
    if (!_listening) return;
    _ticker?.cancel();
    setState(() => _sending = send);
    try {
      final d = await _speech.stop();
      if (d.text.trim().isEmpty) {
        _toast('I didn\'t catch anything. Check your microphone and try again.');
        return;
      }
      if (!send) {
        if (!mounted) return;
        _text.text = [_text.text.trim(), d.text].where((s) => s.isNotEmpty).join(' ');
        _focus.requestFocus();
        return;
      }
      await widget.onSendVoice(d);
    } catch (e) {
      _toast(friendlyError(e));
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  Future<void> _sendText() async {
    if (_locked || !_hasText) return;
    final text = _text.text.trim();
    setState(() => _sending = true);
    try {
      await widget.onSendText(text);
      if (mounted) _text.clear();
    } catch (e) {
      _toast(friendlyError(e));
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedContainer(
      duration: const Duration(milliseconds: 150),
      padding: const EdgeInsets.fromLTRB(18, 6, 6, 6),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(color: _listening ? kRecordRed.withValues(alpha: 0.5) : Colors.grey.shade300),
        boxShadow: [
          BoxShadow(color: Colors.black.withValues(alpha: 0.06), blurRadius: 16, offset: const Offset(0, 4)),
        ],
      ),
      child: _listening ? _listeningRow() : _idleRow(),
    );
  }

  Widget _idleRow() {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Expanded(
          child: Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: Focus(
              onKeyEvent: (node, event) {
                // Enter sends; Shift+Enter makes a new line
                if (event is KeyDownEvent &&
                    event.logicalKey == LogicalKeyboardKey.enter &&
                    !HardwareKeyboard.instance.isShiftPressed) {
                  _sendText();
                  return KeyEventResult.handled;
                }
                return KeyEventResult.ignored;
              },
              child: TextField(
                controller: _text,
                focusNode: _focus,
                enabled: !_sending,
                minLines: 1,
                maxLines: 6,
                style: const TextStyle(fontSize: 14, color: kInk, height: 1.4),
                decoration: InputDecoration(
                  isDense: true,
                  border: InputBorder.none,
                  hintText: widget.busy
                      ? (widget.hint == null ? 'Working on your last update…' : 'Working on it…')
                      : (widget.hint ?? 'Tap the mic and talk, or type your update'),
                  hintStyle: TextStyle(fontSize: 14, color: Colors.grey.shade500),
                ),
              ),
            ),
          ),
        ),
        const SizedBox(width: 8),
        if (_sending)
          const Padding(
            padding: EdgeInsets.all(12),
            child: SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)),
          )
        else ...[
          if (_hasText)
            Padding(
              padding: const EdgeInsets.only(right: 4),
              child: IconButton(
                tooltip: 'Add by voice',
                icon: Icon(Icons.mic_none_rounded, color: _locked ? Colors.grey.shade400 : kBrand),
                onPressed: _locked ? null : _startListening,
              ),
            ),
          _hasText
              ? _RoundButton(icon: Icons.arrow_upward_rounded, tooltip: 'Send', onTap: _locked ? null : _sendText)
              : _RoundButton(icon: Icons.mic_rounded, tooltip: 'Speak your update', onTap: _locked ? null : _startListening),
        ],
      ],
    );
  }

  Widget _listeningRow() {
    final heard = _speech.finalText;
    final live = _speech.interimText;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        const _PulsingDot(),
        const SizedBox(width: 8),
        Text(fmtDuration(_speech.elapsed),
            style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kInk,
                fontFeatures: [FontFeature.tabularFigures()])),
        const SizedBox(width: 12),
        Expanded(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: heard.isEmpty && live.isEmpty
                ? Text('Listening… start talking', style: TextStyle(fontSize: 14, color: Colors.grey.shade500))
                : _LiveText(heard: heard, live: live),
          ),
        ),
        const SizedBox(width: 4),
        IconButton(
          tooltip: 'Discard',
          icon: Icon(Icons.close_rounded, color: Colors.grey.shade600),
          onPressed: _sending ? null : _discard,
        ),
        IconButton(
          tooltip: 'Stop and edit the text',
          icon: Icon(Icons.edit_outlined, color: Colors.grey.shade700),
          onPressed: _sending ? null : () => _finish(send: false),
        ),
        _RoundButton(icon: Icons.check_rounded, tooltip: 'Done, read it', onTap: _sending ? null : () => _finish(send: true)),
      ],
    );
  }
}

/// The words heard so far; the phrase still being recognised is grey. Long dictations show
/// their latest words.
class _LiveText extends StatelessWidget {
  final String heard;
  final String live;
  const _LiveText({required this.heard, required this.live});

  @override
  Widget build(BuildContext context) {
    const maxChars = 220;
    var shown = heard;
    if (heard.length + live.length > maxChars) {
      final keep = (maxChars - live.length).clamp(0, heard.length);
      shown = '…${heard.substring(heard.length - keep)}';
    }
    return Text.rich(
      TextSpan(children: [
        TextSpan(text: shown, style: const TextStyle(color: kInk)),
        if (live.isNotEmpty) TextSpan(text: '${shown.isEmpty ? '' : ' '}$live', style: TextStyle(color: Colors.grey.shade500)),
      ]),
      maxLines: 3,
      overflow: TextOverflow.ellipsis,
      style: const TextStyle(fontSize: 14, height: 1.4),
    );
  }
}

class _RoundButton extends StatelessWidget {
  final IconData icon;
  final String tooltip;
  final VoidCallback? onTap;
  const _RoundButton({required this.icon, required this.tooltip, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final enabled = onTap != null;
    return Tooltip(
      message: tooltip,
      child: Material(
        color: enabled ? kBrand : Colors.grey.shade300,
        shape: const CircleBorder(),
        child: InkWell(
          customBorder: const CircleBorder(),
          onTap: onTap,
          child: SizedBox(width: 44, height: 44, child: Icon(icon, color: Colors.white, size: 22)),
        ),
      ),
    );
  }
}

class _PulsingDot extends StatefulWidget {
  const _PulsingDot();

  @override
  State<_PulsingDot> createState() => _PulsingDotState();
}

class _PulsingDotState extends State<_PulsingDot> with SingleTickerProviderStateMixin {
  late final AnimationController _c =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 900))..repeat(reverse: true);

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: Tween(begin: 0.35, end: 1.0).animate(_c),
      child: Container(width: 10, height: 10, decoration: const BoxDecoration(color: kRecordRed, shape: BoxShape.circle)),
    );
  }
}
