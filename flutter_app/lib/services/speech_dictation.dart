import 'dart:async';
import 'dart:js_interop';
import 'dart:js_interop_unsafe';

/// The browser's speech recognition (Web Speech API). Chrome and Edge only expose it as
/// `webkitSpeechRecognition`, which package:web doesn't bind, so the few members used are
/// declared here.
extension type _Recognition._(JSObject _) implements JSObject {
  external set continuous(bool v);
  external set interimResults(bool v);
  external set lang(String v);
  external set maxAlternatives(int v);
  external set onresult(JSFunction? f);
  external set onerror(JSFunction? f);
  external set onend(JSFunction? f);
  external void start();
  external void stop();
  external void abort();
}

extension type _ResultEvent._(JSObject _) implements JSObject {
  external int get resultIndex;
  external _ResultList get results;
}

extension type _ResultList._(JSObject _) implements JSObject {
  external int get length;
  external _Result item(int index);
}

extension type _Result._(JSObject _) implements JSObject {
  external bool get isFinal;
  external int get length;
  external _Alternative item(int index);
}

extension type _Alternative._(JSObject _) implements JSObject {
  external String get transcript;
}

extension type _ErrorEvent._(JSObject _) implements JSObject {
  external String get error;
}

/// One phrase the browser finalised, with when it was said (seconds from the start).
class DictatedSegment {
  final double start;
  final double end;
  final String text;
  const DictatedSegment(this.start, this.end, this.text);

  List<Object> toJson() => [start, end, text];
}

/// A finished dictation.
class Dictation {
  final String text;
  final Duration duration;
  final List<DictatedSegment> segments;
  const Dictation(this.text, this.duration, this.segments);
}

/// Live speech-to-text in the browser. Words arrive while the person talks ([liveText]);
/// each pause ends a phrase, which becomes a sentence of the transcript.
///
/// Chrome ends a recognition session after a pause or about a minute, so while listening a
/// new session is started whenever one ends.
class SpeechDictation {
  static JSFunction? get _ctor =>
      (globalContext['SpeechRecognition'] ?? globalContext['webkitSpeechRecognition']) as JSFunction?;

  /// False in Firefox (no speech recognition) — offer typing instead.
  static bool get isSupported => _ctor != null;

  _Recognition? _rec;
  bool _listening = false;
  DateTime? _startedAt;
  final List<DictatedSegment> _final = [];
  final Set<int> _finalisedInSession = {};
  String _interim = '';
  double? _phraseStart;
  Completer<void>? _ended;

  void Function()? _onChange;
  void Function(String message)? _onError;

  bool get isListening => _listening;

  Duration get elapsed => _startedAt == null ? Duration.zero : DateTime.now().difference(_startedAt!);

  double get _seconds => elapsed.inMilliseconds / 1000.0;

  /// What has been heard so far, final phrases then the phrase in progress.
  String get finalText => _join(_final.map((s) => s.text));
  String get interimText => _interim.trim();

  /// Starts listening. [lang] is a BCP-47 tag; 'en-IN' suits Indian English and names.
  void start({
    String lang = 'en-IN',
    required void Function() onChange,
    required void Function(String message) onError,
  }) {
    final ctor = _ctor;
    if (ctor == null) {
      throw Exception('Voice needs Chrome or Edge. You can type your update instead.');
    }
    _onChange = onChange;
    _onError = onError;
    _final.clear();
    _interim = '';
    _phraseStart = null;
    _startedAt = DateTime.now();
    _listening = true;
    _startSession(ctor, lang);
  }

  void _startSession(JSFunction ctor, String lang) {
    final rec = ctor.callAsConstructor<_Recognition>();
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.lang = lang;
    _finalisedInSession.clear();
    rec.onresult = ((JSObject e) => _onResult(_ResultEvent._(e))).toJS;
    rec.onerror = ((JSObject e) => _onErrorEvent(_ErrorEvent._(e).error)).toJS;
    rec.onend = ((JSObject _) {
      if (_listening) {
        // the browser stopped after a pause: keep listening in a new session
        try {
          _startSession(ctor, lang);
        } catch (_) {
          _listening = false;
          _onChange?.call();
        }
      } else {
        _ended?.complete();
      }
    }).toJS;
    _rec = rec;
    rec.start();
  }

  void _onResult(_ResultEvent e) {
    final results = e.results;
    final interim = StringBuffer();
    for (var i = e.resultIndex; i < results.length; i++) {
      final r = results.item(i);
      if (r.length == 0) continue;
      final words = r.item(0).transcript.trim();
      if (words.isEmpty) continue;
      _phraseStart ??= (_seconds - 1).clamp(0, double.infinity).toDouble();
      if (r.isFinal) {
        if (_finalisedInSession.add(i)) {
          _final.add(DictatedSegment(_phraseStart!, _seconds, words));
          _phraseStart = null;
        }
      } else {
        interim.write('$words ');
      }
    }
    _interim = interim.toString();
    _onChange?.call();
  }

  void _onErrorEvent(String code) {
    switch (code) {
      case 'no-speech':
      case 'aborted':
        return; // silence, or our own stop: the session simply restarts / ends
      case 'not-allowed':
      case 'service-not-allowed':
        _listening = false;
        _onError?.call('Microphone access is blocked. Allow it from the icon in the address bar, then try again.');
      case 'audio-capture':
        _listening = false;
        _onError?.call('No microphone was found. Plug one in or check your sound settings.');
      case 'network':
        _listening = false;
        _onError?.call('Voice needs an internet connection (the browser\'s speech service). You can type instead.');
      default:
        _listening = false;
        _onError?.call('Voice stopped ($code). You can try again or type your update.');
    }
    _onChange?.call();
  }

  /// Stops and returns everything heard. Waits briefly for the last phrase to be finalised.
  Future<Dictation> stop() async {
    final duration = elapsed;
    _listening = false;
    final rec = _rec;
    if (rec != null) {
      _ended = Completer<void>();
      rec.stop();
      await _ended!.future.timeout(const Duration(milliseconds: 1500), onTimeout: () {});
    }
    // a phrase the browser never finalised still counts
    if (_interim.trim().isNotEmpty) {
      _final.add(DictatedSegment(_phraseStart ?? 0, duration.inMilliseconds / 1000.0, _interim.trim()));
    }
    final result = Dictation(finalText, duration, List.of(_final));
    _reset();
    return result;
  }

  /// Stops without keeping anything.
  void cancel() {
    _listening = false;
    try {
      _rec?.abort();
    } catch (_) {}
    _reset();
  }

  void _reset() {
    final rec = _rec;
    if (rec != null) {
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
    }
    _rec = null;
    _startedAt = null;
    _final.clear();
    _interim = '';
    _phraseStart = null;
    _onChange = null;
    _onError = null;
  }

  /// Phrases -> sentences: "the login api is done" -> "The login api is done."
  static String _join(Iterable<String> phrases) {
    final out = <String>[];
    for (final p in phrases) {
      final t = p.trim();
      if (t.isEmpty) continue;
      final cap = t[0].toUpperCase() + t.substring(1);
      out.add(RegExp(r'[.!?]$').hasMatch(cap) ? cap : '$cap.');
    }
    return out.join(' ');
  }
}
