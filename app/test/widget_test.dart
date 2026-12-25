import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/core/secure_storage.dart';
import 'package:liteagent_app/main.dart';

void main() {
  testWidgets('LiteAgentApp renders ChatScreen', (tester) async {
    final client = LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32);
    await tester.pumpWidget(
      LiteAgentApp(apiClient: client, configStore: const SecureConfigStore()),
    );
    expect(find.text('LiteAgent'), findsOneWidget);
    expect(find.text('Send'), findsOneWidget);
  });
}
