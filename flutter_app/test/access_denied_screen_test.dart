import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:global_buildestate_app/screens/access_denied_screen.dart';

void main() {
  testWidgets('access denied screen shows exact message and returns to sign in', (tester) async {
    var tapped = false;
    await tester.pumpWidget(MaterialApp(
      home: AccessDeniedScreen(onBack: () => tapped = true),
    ));

    expect(find.text('Access Not Granted'), findsOneWidget);
    expect(
      find.textContaining('Your Google account does not currently have access'),
      findsOneWidget,
    );
    await tester.tap(find.text('Back to Sign In'));
    expect(tapped, isTrue);
  });
}
