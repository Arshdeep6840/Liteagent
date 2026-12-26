import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/voice/voice_controller.dart';
import 'package:liteagent_app/features/voice/voice_settings_screen.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test('VoiceSettings round-trips and clamps ranges cleanly', () {
    final cfg = VoiceSettings.fromJson({
      'enabled': true,
      'wake_word_enabled': true,
      'wake_phrase': 'Hey Lite',
      'mode': 'continuous',
      'speech_speed': 5.0,
      'silence_timeout_ms': 100,
    });
    expect(cfg.enabled, isTrue);
    expect(cfg.mode, 'continuous');
    expect(cfg.speechSpeed, 2.0);
    expect(cfg.silenceTimeoutMs, 500);
    expect(cfg.toJson()['wake_phrase'], 'Hey Lite');
  });

  test('stripWakePhrase removes leading Hey Lite variations', () {
    expect(stripWakePhrase('Hey Lite, open Chrome'), 'open Chrome');
    expect(stripWakePhrase('hey light what is the weather'), 'what is the weather');
    expect(stripWakePhrase('check my system status'), 'check my system status');
  });

  testWidgets('VoiceSettingsScreen displays honest engine status & platform notes',
      (tester) async {
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/api/v1/voice/status') {
        return http.Response(
          '{"stt_available":false,"stt_engine":"unavailable",'
          '"tts_available":false,"tts_engine":"unavailable",'
          '"wakeword_available":false,"wakeword_model_exists":false}',
          200,
        );
      }
      if (req.url.path == '/api/v1/voice/settings') {
        return http.Response(
          '{"enabled":true,"wake_word_enabled":false,"wake_phrase":"Hey Lite",'
          '"mode":"push_to_talk","tts_enabled":true,"language":"en-US",'
          '"speech_speed":1.0,"silence_timeout_ms":1500}',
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

    final voiceClient = VoiceLoopClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );

    await tester.pumpWidget(
      MaterialApp(
        home: VoiceSettingsScreen(apiClient: client, voiceClient: voiceClient),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Engine Status'), findsOneWidget);
    expect(find.text('No hey_lite.onnx'), findsOneWidget);
    await tester.drag(find.byType(ListView), const Offset(0, -500));
    await tester.pumpAndSettle();
    expect(find.text('Platform Limitations'), findsOneWidget);
    voiceClient.dispose();
  });
}
