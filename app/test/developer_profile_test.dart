import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/profile/developer_profile.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test('DeveloperProfile omits unset fields and filters unsafe social URLs', () {
    final profile = DeveloperProfile.fromJson({
      'is_visible': true,
      'has_profile': true,
      'display_name': 'Arshdeep Singh',
      'phone': '+91 98765 43210',
      'social_links': [
        {'platform': 'github', 'label': 'GitHub', 'url': 'https://github.com/Arshdeep6840'},
        {'platform': 'other', 'label': 'Bad', 'url': 'javascript:alert(1)'},
      ],
    });

    expect(profile.shouldDisplay, isTrue);
    expect(profile.email, isEmpty);
    expect(profile.bio, isEmpty);
    expect(profile.socialLinks.length, 1);
    expect(profile.socialLinks.first.label, 'GitHub');

    final hidden = DeveloperProfile.fromJson({'is_visible': false, 'has_profile': false});
    expect(hidden.shouldDisplay, isFalse);
  });

  testWidgets('DeveloperProfile dialog renders only fields set by admin', (tester) async {
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/api/v1/profile') {
        return http.Response(
          '{"is_visible":true,"has_profile":true,"display_name":"Arshdeep",'
          '"professional_title":"AI Developer","phone":"+91 98765 43210",'
          '"social_links":[{"platform":"instagram","label":"@arshdeep.dev",'
          '"url":"https://www.instagram.com/arshdeep.dev/"}]}',
          200,
        );
      }
      return http.Response('{}', 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final ctrl = DeveloperProfileController(apiClient: client);
    await ctrl.refresh();

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (context) => ElevatedButton(
              onPressed: () => showDeveloperProfileSheet(context, controller: ctrl),
              child: const Text('Open Profile'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open Profile'));
    await tester.pumpAndSettle();

    expect(find.text('Arshdeep'), findsOneWidget);
    expect(find.text('AI Developer'), findsOneWidget);
    expect(find.text('+91 98765 43210'), findsOneWidget);
    expect(find.text('@arshdeep.dev'), findsOneWidget);
    // Unset email/bio/GitHub must not appear.
    expect(find.byIcon(Icons.mail_outline_rounded), findsNothing);
    expect(find.text('GitHub'), findsNothing);
    ctrl.dispose();
  });
}
