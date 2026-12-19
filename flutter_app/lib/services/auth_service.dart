import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:google_sign_in/google_sign_in.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'api_service.dart' show ApiService;

/// A project the user may open, and their role on it (owner | admin | editor | viewer).
class ProjectAccess {
  final int id;
  final String name;
  final String role;

  const ProjectAccess({required this.id, required this.name, required this.role});

  factory ProjectAccess.fromJson(Map<String, dynamic> j) =>
      ProjectAccess(id: j['id'] as int, name: j['name'] as String, role: j['role'] as String);
}

class AuthUser {
  final int id;
  final String email;
  final String? name;
  final String? picture;
  final String role;
  final List<String> modules;
  final List<ProjectAccess> projects;

  const AuthUser({
    required this.id,
    required this.email,
    this.name,
    this.picture,
    required this.role,
    required this.modules,
    this.projects = const [],
  });

  factory AuthUser.fromJson(Map<String, dynamic> j) => AuthUser(
        id: j['id'] as int,
        email: j['email'] as String,
        name: j['name'] as String?,
        picture: j['picture'] as String?,
        role: j['role'] as String,
        modules: (j['modules'] as List).cast<String>(),
        projects: ((j['projects'] as List?) ?? const [])
            .map((e) => ProjectAccess.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

/// App-wide authentication state. Holds the backend session JWT and the
/// signed-in user's profile + accessible modules.
class AuthService extends ChangeNotifier {
  AuthService._();
  static final AuthService instance = AuthService._();

  static const _tokenKey = 'auth_token';

  static const _scopes = ['email', 'profile'];

  /// On web the client ID comes from the backend (/api/auth/config), which
  /// reads it from the server environment, so it is never built into the app.
  /// The web plugin starts as soon as GoogleSignIn is created, so on web it is
  /// created in init() once the ID is known. Mobile reads its client
  /// configuration from the platform project files.
  GoogleSignIn? _googleSignIn = kIsWeb ? null : GoogleSignIn(scopes: _scopes);

  /// False when the server has no GOOGLE_CLIENT_ID (or could not be reached):
  /// the sign-in screen then hides the Google button.
  bool get googleSignInAvailable => _googleSignIn != null;

  bool _initialized = false;
  bool _signingIn = false;
  bool _googleLoginInFlight = false;
  String? _token;
  AuthUser? _user;
  String? _error;
  bool _accessDenied = false;
  String? _accessDeniedMessage;

  bool get initialized => _initialized;
  bool get signingIn => _signingIn;
  bool get isAuthenticated => _token != null && _user != null;
  AuthUser? get user => _user;
  String? get error => _error;
  bool get accessDenied => _accessDenied;
  String? get accessDeniedMessage => _accessDeniedMessage;
  Set<String> get modules => _user?.modules.toSet() ?? {};
  bool get isAdmin => _user?.role == 'admin';

  /// The projects the user may open (global admins: every active project, as owner).
  List<ProjectAccess> get projects => _user?.projects ?? const [];

  /// Sees every project: the admin role, or a role with the "All projects access" permission.
  bool get hasAllProjects => isAdmin || modules.contains('all_projects');

  /// Signed in, but not yet added to any project (open signup lands here).
  bool get hasNoProjects => !hasAllProjects && projects.isEmpty;

  /// Admin or owner of at least one project: may manage that project's members and floors.
  bool get managesAnyProject =>
      isAdmin || projects.any((p) => p.role == 'admin' || p.role == 'owner');

  /// Static access for API clients.
  static Map<String, String> get authHeaders {
    final t = instance._token;
    return t == null ? {} : {'Authorization': 'Bearer $t'};
  }

  static const accessDeniedCode = 'ACCESS_NOT_GRANTED';

  static bool isAccessDeniedResponse(http.Response res) {
    if (res.statusCode != 403) return false;
    try {
      final body = jsonDecode(res.body);
      final detail = body is Map ? body['detail'] : null;
      return detail is Map && detail['code'] == accessDeniedCode;
    } catch (_) {
      return false;
    }
  }

  static String? accessDeniedMessageFromResponse(http.Response res) {
    try {
      final body = jsonDecode(res.body);
      final detail = body is Map ? body['detail'] : null;
      if (detail is Map && detail['code'] == accessDeniedCode) {
        return detail['message']?.toString();
      }
    } catch (_) {}
    return null;
  }

  /// Restore a stored session and start listening for Google sign-in events
  /// (the web "Sign in with Google" button reports through this stream).
  Future<void> init() async {
    if (kIsWeb) await _loadWebClientId();
    _googleSignIn?.onCurrentUserChanged.listen((account) async {
      if (account != null && !isAuthenticated) {
        await _loginWithGoogleAccount(account);
      }
    });

    try {
      final prefs = await SharedPreferences.getInstance();
      final stored = prefs.getString(_tokenKey);
      if (stored != null) {
        _token = stored;
        final me = await http.get(
          Uri.parse('${ApiService.baseUrl}/api/auth/me'),
          headers: {'Authorization': 'Bearer $stored'},
        ).timeout(const Duration(seconds: 10));
        if (me.statusCode == 200) {
          _user = AuthUser.fromJson(jsonDecode(me.body) as Map<String, dynamic>);
        } else {
          await _clearSession();
        }
      }
    } catch (_) {
      _token = null;
      _user = null;
    }
    _initialized = true;
    notifyListeners();

    // The web GIS button reports through onCurrentUserChanged, but a Google
    // account can already be current before that listener observes a change.
    // Check it explicitly so a persisted/reused Google session still reaches
    // the backend allowlist check instead of silently staying on sign-in.
    if (!isAuthenticated) {
      final currentUser = _googleSignIn?.currentUser;
      if (currentUser != null) {
        await _loginWithGoogleAccount(currentUser);
      }
    }

    // Non-web platforms can attempt silent sign-in; on web the GIS button flow
    // handles this via onCurrentUserChanged.
    if (!kIsWeb && !isAuthenticated) {
      try {
        final account = await _googleSignIn?.signInSilently();
        if (account != null && !isAuthenticated) {
          await _loginWithGoogleAccount(account);
        }
      } catch (_) {}
    }
  }

  Future<void> _loadWebClientId() async {
    try {
      final res = await http
          .get(Uri.parse('${ApiService.baseUrl}/api/auth/config'))
          .timeout(const Duration(seconds: 10));
      if (res.statusCode != 200) return;
      final id = (jsonDecode(res.body) as Map)['google_client_id'];
      if (id is String && id.trim().isNotEmpty) {
        _googleSignIn = GoogleSignIn(clientId: id.trim(), scopes: _scopes);
      }
    } catch (_) {}
  }

  /// Programmatic sign-in for non-web platforms (web uses the rendered button).
  Future<void> signInWithGoogle() async {
    try {
      _error = null;
      final googleSignIn = _googleSignIn;
      if (googleSignIn == null) {
        throw Exception('Google sign-in is not configured on the server.');
      }
      final account = await googleSignIn.signIn();
      if (account != null) await _loginWithGoogleAccount(account);
    } catch (e) {
      _error = 'Sign-in failed: $e';
      notifyListeners();
    }
  }

  /// Dev-mode shortcut: skips Google OAuth, gets a real JWT from the backend.
  Future<void> signInAsDevUser() async {
    _signingIn = true;
    _error = null;
    notifyListeners();
    try {
      final res = await http
          .post(
            Uri.parse('${ApiService.baseUrl}/api/auth/dev-login'),
            headers: {'Content-Type': 'application/json'},
          )
          .timeout(const Duration(seconds: 10));
      if (res.statusCode != 200) {
        String detail = 'Dev login failed (${res.statusCode}).';
        try {
          detail = (jsonDecode(res.body) as Map)['detail']?.toString() ?? detail;
        } catch (_) {}
        throw Exception(detail);
      }
      final data = jsonDecode(res.body) as Map<String, dynamic>;
      _token = data['token'] as String;
      _user = AuthUser.fromJson(data['user'] as Map<String, dynamic>);
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_tokenKey, _token!);
    } catch (e) {
      _error = e.toString().replaceFirst('Exception: ', '');
      await _clearSession();
    } finally {
      _signingIn = false;
      notifyListeners();
    }
  }

  Future<void> _loginWithGoogleAccount(GoogleSignInAccount account) async {
    if (_googleLoginInFlight) return;
    _googleLoginInFlight = true;
    _signingIn = true;
    _error = null;
    _accessDenied = false;
    _accessDeniedMessage = null;
    notifyListeners();
    try {
      final auth = await account.authentication;
      final idToken = auth.idToken;
      if (idToken == null) {
        throw Exception('Google did not return an ID token.');
      }
      final res = await http
          .post(
            Uri.parse('${ApiService.baseUrl}/api/auth/google'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'id_token': idToken}),
          )
          .timeout(const Duration(seconds: 15));
      if (res.statusCode != 200) {
        if (AuthService.isAccessDeniedResponse(res)) {
          _accessDenied = true;
          _accessDeniedMessage = AuthService.accessDeniedMessageFromResponse(res);
          await _clearSession();
          try {
            await _googleSignIn?.signOut();
          } catch (_) {}
          return;
        }
        String detail = 'Sign-in was rejected by the server.';
        try {
          detail = (jsonDecode(res.body) as Map)['detail']?.toString() ?? detail;
        } catch (_) {}
        throw Exception(detail);
      }
      final data = jsonDecode(res.body) as Map<String, dynamic>;
      _token = data['token'] as String;
      _user = AuthUser.fromJson(data['user'] as Map<String, dynamic>);
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_tokenKey, _token!);
    } catch (e) {
      _error = e.toString().replaceFirst('Exception: ', '');
      await _clearSession();
    } finally {
      _googleLoginInFlight = false;
      _signingIn = false;
      notifyListeners();
    }
  }

  /// Refresh profile/modules from the backend (e.g. after a role change).
  Future<void> refreshProfile() async {
    if (_token == null) return;
    try {
      final me = await http.get(
        Uri.parse('${ApiService.baseUrl}/api/auth/me'),
        headers: authHeaders,
      ).timeout(const Duration(seconds: 10));
      if (me.statusCode == 200) {
        _user = AuthUser.fromJson(jsonDecode(me.body) as Map<String, dynamic>);
        notifyListeners();
      } else if (me.statusCode == 401) {
        await signOut();
      }
    } catch (_) {}
  }

  void clearAccessDenied() {
    _accessDenied = false;
    _accessDeniedMessage = null;
    notifyListeners();
  }

  @visibleForTesting
  void debugSetAccessDenied() {
    _accessDenied = true;
    _accessDeniedMessage = null;
    notifyListeners();
  }

  Future<void> signOut() async {
    _accessDenied = false;
    _accessDeniedMessage = null;
    await _clearSession();
    try {
      await _googleSignIn?.signOut();
    } catch (_) {}
    notifyListeners();
  }

  /// Called by API clients when the backend answers 401.
  static void handleUnauthorized() {
    if (instance.isAuthenticated) instance.signOut();
  }

  Future<void> _clearSession() async {
    _token = null;
    _user = null;
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_tokenKey);
    } catch (_) {}
  }
}
