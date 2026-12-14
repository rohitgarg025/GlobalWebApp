import 'package:flutter/material.dart';

import '../services/auth_service.dart';
import 'access_denied_screen.dart';
import '../widgets/google_sign_in_button_stub.dart'
    if (dart.library.js_interop) '../widgets/google_sign_in_button_web.dart';

// ─── Dev / test mode button ───────────────────────────────────────────────────

class _DevLoginButton extends StatelessWidget {
  const _DevLoginButton();

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: double.infinity,
      child: OutlinedButton.icon(
        style: OutlinedButton.styleFrom(
          side: BorderSide(color: Colors.grey.shade300),
          padding: const EdgeInsets.symmetric(vertical: 12),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
          foregroundColor: Colors.grey.shade700,
        ),
        onPressed: () => AuthService.instance.signInAsDevUser(),
        icon: const Icon(Icons.developer_mode_outlined, size: 18),
        label: const Text('Dev login (local only)', style: TextStyle(fontSize: 13)),
      ),
    );
  }
}

const bool _kDevLoginEnabled = bool.fromEnvironment('ENABLE_DEV_LOGIN');

const Color _kBrand = Color(0xFF0066CC);

class SignInScreen extends StatelessWidget {
  const SignInScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: AuthService.instance,
      builder: (context, _) => _buildContent(context),
    );
  }

  Widget _buildContent(BuildContext context) {
    final auth = AuthService.instance;
    if (auth.accessDenied) {
      return AccessDeniedScreen(
        onBack: auth.clearAccessDenied,
        message: auth.accessDeniedMessage,
      );
    }
    return Scaffold(
      backgroundColor: const Color(0xFFF5F7FA),
      body: Center(
        child: Card(
          margin: const EdgeInsets.all(24),
          child: Container(
            width: 400,
            padding: const EdgeInsets.all(40),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 64,
                  height: 64,
                  decoration: BoxDecoration(
                    color: _kBrand,
                    borderRadius: BorderRadius.circular(16),
                  ),
                  child: const Icon(Icons.domain, color: Colors.white, size: 36),
                ),
                const SizedBox(height: 20),
                const Text(
                  'Global Buildestate',
                  style: TextStyle(
                    fontSize: 22,
                    fontWeight: FontWeight.w700,
                    color: _kBrand,
                  ),
                ),
                const Text(
                  'Operating System',
                  style: TextStyle(fontSize: 13, color: Colors.grey),
                ),
                const SizedBox(height: 32),
                const Text(
                  'Sign in with your Google account to continue',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 13, color: Colors.black54),
                ),
                const SizedBox(height: 20),
                if (auth.signingIn)
                  const Padding(
                    padding: EdgeInsets.all(12),
                    child: CircularProgressIndicator(),
                  )
                else ...[
                  if (auth.googleSignInAvailable)
                    buildGoogleSignInButton()
                  else
                    Text(
                      'Google sign-in is not set up on this server yet.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                    ),
                  if (_kDevLoginEnabled) ...[
                    const SizedBox(height: 12),
                    const Row(
                      children: [
                        Expanded(child: Divider()),
                        Padding(
                          padding: EdgeInsets.symmetric(horizontal: 12),
                          child: Text('or', style: TextStyle(fontSize: 12, color: Colors.grey)),
                        ),
                        Expanded(child: Divider()),
                      ],
                    ),
                    const SizedBox(height: 12),
                    _DevLoginButton(),
                  ],
                ],
                if (auth.error != null) ...[
                  const SizedBox(height: 20),
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: Colors.red.shade50,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Text(
                      auth.error!,
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12, color: Colors.red.shade800),
                    ),
                  ),
                ],
                const SizedBox(height: 24),
                Text(
                  'New users are signed in as guests with access to the '
                  'Report Transformer. Contact an administrator for wider access.',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 11, color: Colors.grey.shade500),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
