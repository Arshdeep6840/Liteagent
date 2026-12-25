import 'dart:async';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/features/offline/local_llm.dart';
import 'package:liteagent_app/features/offline/model_manager.dart';
import 'package:path/path.dart' as p;

class _SpyLlmBackend implements LocalLlmBackend {
  bool disposed = false;

  @override
  Future<void> init(String modelPath) async {
    disposed = false;
  }

  @override
  Stream<String> generate(String prompt) async* {
    yield 'ok';
  }

  @override
  Future<void> dispose() async {
    disposed = true;
  }
}

void main() {
  test('downloads GGUF with progress, verifies SHA-256, and renames atomically', () async {
    final tmp = await Directory.systemTemp.createTemp('liteagent_mm_');
    addTearDown(() => tmp.delete(recursive: true));

    final payload = [0x47, 0x47, 0x55, 0x46, 1, 2, 3, 4];
    final expectedHash = sha256.convert(payload).toString();
    final mockHttp = MockClient.streaming((req, _) async {
      return http.StreamedResponse(
        Stream.fromIterable([payload.sublist(0, 4), payload.sublist(4)]),
        200,
        contentLength: payload.length,
      );
    });

    final manager = OfflineModelManager(
      modelsDirProvider: () async => tmp,
      freeBytesProvider: (_) async => 2 * 1024 * 1024 * 1024,
      client: mockHttp,
    );

    final progress = <(int, int)>[];
    final file = await manager.downloadModel(
      url: Uri.parse('https://example.com/model.gguf'),
      filename: 'test.gguf',
      expectedSha256: expectedHash,
      onProgress: (r, t) => progress.add((r, t)),
    );

    expect(await file.exists(), isTrue);
    expect(await File('${file.path}.part').exists(), isFalse);
    expect(progress, [(4, 8), (8, 8)]);
  });

  test('SHA-256 mismatch, cancel, non-HTTPS, and low disk space clean up .part', () async {
    final tmp = await Directory.systemTemp.createTemp('liteagent_mm_err_');
    addTearDown(() => tmp.delete(recursive: true));

    final payload = [0x47, 0x47, 0x55, 0x46, 9, 9];
    final mockHttp = MockClient.streaming((req, _) async {
      return http.StreamedResponse(
        Stream.value(payload),
        200,
        contentLength: payload.length,
      );
    });

    final manager = OfflineModelManager(
      modelsDirProvider: () async => tmp,
      freeBytesProvider: (_) async => 1024 * 1024 * 1024,
      client: mockHttp,
    );

    // Non-HTTPS rejected
    await expectLater(
      manager.downloadModel(url: Uri.parse('http://example.com/m.gguf'), filename: 'm.gguf'),
      throwsArgumentError,
    );

    // SHA-256 mismatch deletes .part
    await expectLater(
      manager.downloadModel(
        url: Uri.parse('https://example.com/m.gguf'),
        filename: 'bad.gguf',
        expectedSha256: '0' * 64,
      ),
      throwsException,
    );
    expect(await File(p.join(tmp.path, 'bad.gguf.part')).exists(), isFalse);
    expect(await File(p.join(tmp.path, 'bad.gguf')).exists(), isFalse);

    // Insufficient disk space blocks download
    final lowDiskManager = OfflineModelManager(
      modelsDirProvider: () async => tmp,
      freeBytesProvider: (_) async => 100 * 1024 * 1024,
      client: mockHttp,
    );
    await expectLater(
      lowDiskManager.downloadModel(
        url: Uri.parse('https://example.com/m.gguf'),
        filename: 'big.gguf',
      ),
      throwsException,
    );

    // Mid-download cancel deletes .part
    final ctrl = StreamController<List<int>>();
    final cancelHttp = MockClient.streaming((req, _) async {
      return http.StreamedResponse(ctrl.stream, 200, contentLength: 100);
    });
    final cancelManager = OfflineModelManager(
      modelsDirProvider: () async => tmp,
      freeBytesProvider: (_) async => 2 * 1024 * 1024 * 1024,
      client: cancelHttp,
    );
    final fut = cancelManager.downloadModel(
      url: Uri.parse('https://example.com/m.gguf'),
      filename: 'cancel.gguf',
    );
    ctrl.add([0x47, 0x47]);
    cancelManager.cancelDownload();
    ctrl.add([0x55, 0x46]);
    await expectLater(fut, throwsException);
    await ctrl.close();
    expect(await File(p.join(tmp.path, 'cancel.gguf.part')).exists(), isFalse);
  });

  test('rejects invalid GGUF magic bytes and disposes LocalLlmBackend on delete', () async {
    final tmp = await Directory.systemTemp.createTemp('liteagent_mm_val_');
    addTearDown(() => tmp.delete(recursive: true));

    final badFile = File(p.join(tmp.path, 'fake.gguf'));
    await badFile.writeAsBytes([1, 2, 3, 4]);

    final backend = _SpyLlmBackend();
    final llm = OfflineLocalLlmService(modelPath: '', backend: backend);
    final manager = OfflineModelManager(modelsDirProvider: () async => tmp, localLlm: llm);

    await expectLater(manager.importLocalFile(badFile), throwsArgumentError);

    final goodFile = File(p.join(tmp.path, 'real.gguf'));
    await goodFile.writeAsBytes([0x47, 0x47, 0x55, 0x46, 0, 0]);
    final imported = await manager.importLocalFile(goodFile);
    await manager.activateModel(imported.path);
    await llm.ensureLoaded();
    expect(llm.isLoaded, isTrue);

    await manager.deleteModel(imported.path);
    expect(backend.disposed, isTrue);
    expect(await imported.exists(), isFalse);
  });
}
