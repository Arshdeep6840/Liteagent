import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/features/voice/mobile_wake_service.dart';

void main() {
  test('encodePcm16Wav writes valid 16kHz mono RIFF/WAVE header', () {
    final pcm = Uint8List(3200); // 100 ms @ 16 kHz mono PCM16
    final wav = encodePcm16Wav(pcm, sampleRate: 16000, numChannels: 1);

    expect(wav.length, 44 + pcm.length);
    expect(String.fromCharCodes(wav.sublist(0, 4)), 'RIFF');
    expect(String.fromCharCodes(wav.sublist(8, 12)), 'WAVE');
    expect(String.fromCharCodes(wav.sublist(12, 16)), 'fmt ');
    expect(String.fromCharCodes(wav.sublist(36, 40)), 'data');

    final data = ByteData.sublistView(wav);
    expect(data.getUint32(4, Endian.little), 36 + pcm.length);
    expect(data.getUint16(20, Endian.little), 1); // PCM
    expect(data.getUint16(22, Endian.little), 1); // mono
    expect(data.getUint32(24, Endian.little), 16000);
    expect(data.getUint32(28, Endian.little), 32000);
    expect(data.getUint16(34, Endian.little), 16);
    expect(data.getUint32(40, Endian.little), pcm.length);
  });

  test('computePcm16Rms distinguishes silence from speech energy', () {
    final silence = Uint8List(640);
    expect(computePcm16Rms(silence), 0.0);

    final loud = Uint8List(640);
    final view = ByteData.sublistView(loud);
    for (var i = 0; i < 320; i++) {
      view.setInt16(i * 2, i.isEven ? 8000 : -8000, Endian.little);
    }
    expect(computePcm16Rms(loud), greaterThan(0.2));
  });

  test('buildWakeWordWsUri maps HTTP and HTTPS URLs cleanly', () {
    expect(
      buildWakeWordWsUri('https://edition-hexagon-earthy.ngrok-free.dev/').toString(),
      'wss://edition-hexagon-earthy.ngrok-free.dev/api/v1/voice/wakeword',
    );
    expect(
      buildWakeWordWsUri('http://127.0.0.1:8000').toString(),
      'ws://127.0.0.1:8000/api/v1/voice/wakeword',
    );
  });
}
