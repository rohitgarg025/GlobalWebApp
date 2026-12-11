import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:global_buildestate_app/screens/sign_in_screen.dart';
import 'package:global_buildestate_app/services/auth_service.dart';

void main() {
  tearDown(() {
    AuthService.instance.clearAccessDenied();
  });

  test('ACCESS_NOT_GRANTED 403 is detected specifically', () {
    final denied = http.Response(
      jsonEncode({
        'detail': {
          'code': 'ACCESS_NOT_GRANTED',
          'message': 'Your Google account does not currently have access to Global Buildestate. Please contact your administrator to request access.',
        }
      }),
      403,
    );
    final other403 = http.Response(jsonEncode({'detail': 'Forbidden'}), 403);
    final invalid = http.Response(jsonEncode({'detail': 'Invalid token'}), 401);

    expect(AuthService.isAccessDeniedResponse(denied), isTrue);
    expect(AuthService.accessDeniedMessageFromResponse(denied), contains('Your Google account'));
    expect(AuthService.isAccessDeniedResponse(other403), isFalse);
    expect(AuthService.isAccessDeniedResponse(invalid), isFalse);
  });

  testWidgets('access denied state renders screen and back returns to sign in', (tester) async {
    AuthService.instance.debugSetAccessDenied();
    await tester.pumpWidget(const MaterialApp(home: SignInScreen()));

    expect(find.text('Access Not Granted'), findsOneWidget);
    expect(find.text('Back to Sign In'), findsOneWidget);
    expect(find.text('Sign in with Google'), findsNothing);

    await tester.tap(find.text('Back to Sign In'));
    await tester.pump();
    expect(find.text('Access Not Granted'), findsNothing);
    expect(find.text('Sign in with Google'), findsOneWidget);
  });

  testWidgets('dev login is hidden unless ENABLE_DEV_LOGIN is set', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: SignInScreen()));
    expect(find.text('Dev login (local only)'), findsNothing);
  });
}
