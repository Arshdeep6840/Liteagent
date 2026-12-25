import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/secure_storage.dart';
import 'features/chat/chat_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  const store = SecureConfigStore();
  final url = await store.loadHubUrl();
  final token = (await store.loadApiToken()) ?? '';
  final client = LiteAgentApiClient(baseUrl: url, apiToken: token);
  runApp(LiteAgentApp(apiClient: client, configStore: store));
}

class LiteAgentApp extends StatelessWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;

  const LiteAgentApp({super.key, required this.apiClient, required this.configStore});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'LiteAgent',
      theme: ThemeData.dark(useMaterial3: true),
      home: ChatScreen(apiClient: apiClient, configStore: configStore),
    );
  }
}
