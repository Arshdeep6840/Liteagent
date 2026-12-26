import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/secure_storage.dart';
import 'core/theme.dart';
import 'features/chat/chat_screen.dart';

final ThemeController appThemeController = ThemeController(ThemeMode.dark);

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
    return ValueListenableBuilder<ThemeMode>(
      valueListenable: appThemeController,
      builder: (context, mode, _) => MaterialApp(
        title: 'Lite Agent',
        debugShowCheckedModeBanner: false,
        theme: buildLiteAgentLightTheme(),
        darkTheme: buildLiteAgentDarkTheme(),
        themeMode: mode,
        home: ChatScreen(
          apiClient: apiClient,
          configStore: configStore,
          themeController: appThemeController,
        ),
      ),
    );
  }
}
