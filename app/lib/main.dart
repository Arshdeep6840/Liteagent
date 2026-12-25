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
    final scheme = ColorScheme.fromSeed(
      seedColor: const Color(0xFF0EA5E9),
      brightness: Brightness.dark,
    );
    return MaterialApp(
      title: 'LiteAgent',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: scheme,
        scaffoldBackgroundColor: const Color(0xFF0B1120),
        cardTheme: CardThemeData(
          color: const Color(0xFF111827),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        ),
        inputDecorationTheme: InputDecorationTheme(
          filled: true,
          fillColor: const Color(0xFF111827),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        ),
      ),
      home: ChatScreen(apiClient: apiClient, configStore: configStore),
    );
  }
}
