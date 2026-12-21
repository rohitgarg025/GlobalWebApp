import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';

import 'package:flutter/foundation.dart';

/// window.gbeVoiceAI, defined by web/voice_ai.js.
extension type _VoiceAIJs._(JSObject _) implements JSObject {
  external JSPromise<JSAny?> init();
  external JSPromise<JSAny?> setup();
  external JSString status();
  external void onChange(JSFunction listener);
  external JSPromise<JSString> extract(JSString payload);
}

@JS('gbeVoiceAI')
external _VoiceAIJs? get _voiceAI;

const List<String> _kWeekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/// On-device AI that rephrases a spoken update into clean tasks, inside this browser
/// (Chrome's built-in model, or an open model via WebLLM). No API, nothing runs on our server.
/// When it isn't available, the server's built-in rules read the tasks instead ("basic mode").
class VoiceAI extends ChangeNotifier {
  VoiceAI._();
  static final VoiceAI instance = VoiceAI._();

  /// checking | needs-setup | loading | ready | unsupported | error
  String status = 'checking';
  String engine = ''; // chrome-ai | webllm
  double progress = 0;
  String message = '';
  bool _started = false;

  bool get isReady => status == 'ready';
  bool get needsSetup => status == 'needs-setup';
  bool get isLoading => status == 'loading' || status == 'checking';
  bool get isBasicMode => status == 'unsupported' || status == 'error';

  String get engineLabel => engine == 'chrome-ai' ? 'Chrome\'s built-in model' : 'an open model in your browser';

  /// Finds out what this browser can do; loads the model straight away if it's already here.
  Future<void> init() async {
    if (_started) return;
    _started = true;
    var js = _voiceAI;
    // the module script can finish loading a moment after Flutter starts
    for (var i = 0; js == null && i < 20; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 250));
      js = _voiceAI;
    }
    if (js == null) {
      _apply({'status': 'unsupported', 'message': 'On-device AI isn\'t loaded on this page, so basic mode is used.'});
      return;
    }
    js.onChange(((JSString s) => _apply(jsonDecode(s.toDart) as Map<String, dynamic>)).toJS);
    _apply(jsonDecode(js.status().toDart) as Map<String, dynamic>);
    try {
      await js.init().toDart;
    } catch (e) {
      _apply({'status': 'error', 'message': 'On-device AI couldn\'t start, so basic mode is used.'});
    }
  }

  /// The one-time download. Call it from a button press: the browser asks for that.
  Future<void> setup() async {
    final js = _voiceAI;
    if (js == null) return;
    try {
      await js.setup().toDart;
    } catch (_) {
      // the status listener has already reported the error
    }
  }

  /// The rephrased task list for [transcript], or null if on-device AI isn't ready or failed
  /// (the server then reads the tasks itself).
  Future<Map<String, dynamic>?> extract(String transcript, {required String speaker, List<String> people = const []}) async {
    final js = _voiceAI;
    if (js == null || !isReady) return null;
    final now = DateTime.now();
    final payload = jsonEncode({
      'transcript': transcript,
      'today': '${now.year}-${now.month.toString().padLeft(2, '0')}-${now.day.toString().padLeft(2, '0')}',
      'weekday': _kWeekdays[now.weekday - 1],
      'speaker': speaker,
      'people': people,
    });
    try {
      final out = await js.extract(payload.toJS).toDart.timeout(const Duration(minutes: 3));
      return jsonDecode(out.toDart) as Map<String, dynamic>;
    } catch (e) {
      debugPrint('On-device AI failed, using basic mode: $e');
      return null;
    }
  }

  void _apply(Map<String, dynamic> s) {
    status = s['status'] as String? ?? status;
    engine = s['engine'] as String? ?? engine;
    progress = (s['progress'] as num?)?.toDouble() ?? progress;
    message = s['message'] as String? ?? '';
    notifyListeners();
  }
}
