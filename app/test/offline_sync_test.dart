import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/offline/canonical_sync.dart';
import 'package:liteagent_app/features/offline/sync_service.dart';

void main() {
  test('deterministic LWW compare orders by updated_at, version, device_id', () {
    final base = {
      'id': 't1',
      'updated_at': '2026-12-27T10:00:00.000Z',
      'version': 1,
      'device_id': 'device-a',
      'title': 'A',
    };
    final newerTs = {...base, 'updated_at': '2026-12-27T11:00:00.000Z'};
    final newerVer = {...base, 'version': 2};
    final newerDev = {...base, 'device_id': 'device-b'};

    expect(compareLww(base, newerTs), greaterThan(0));
    expect(compareLww(newerTs, base), lessThan(0));
    expect(compareLww(base, newerVer), greaterThan(0));
    expect(compareLww(base, newerDev), greaterThan(0));
    expect(compareLww(base, {...base}), 0);
  });

  test('local writes coalesce in outbox, bump version, and deletes tombstone', () async {
    final store = InMemoryOfflineSyncStore();
    final service = OfflineSyncService(
      apiClient: LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32),
      store: store,
    );
    final created = await service.saveLocalEntity(
      'task',
      {'id': 'task-1', 'title': 'First', 'status': 'pending'},
      entityId: 'task-1',
    );
    expect(created['version'], 1);
    expect(created['device_id'], startsWith('device-'));

    final updated = await service.saveLocalEntity(
      'task',
      {'title': 'Second', 'status': 'in_progress'},
      entityId: 'task-1',
    );
    expect(updated['version'], 2);
    expect(updated['title'], 'Second');
    expect(updated['status'], 'in_progress');

    var outbox = await store.listOutbox();
    expect(outbox.length, 1);
    expect(outbox.first['entity_id'], 'task-1');
    final queued = jsonDecode(outbox.first['data_json'] as String) as Map<String, dynamic>;
    expect(queued['title'], 'Second');
    expect(queued['version'], 2);

    await service.deleteLocalEntity('task', 'task-1');
    outbox = await store.listOutbox();
    expect(outbox.length, 1);
    expect(outbox.first['deleted'], 1);
    final tomb = jsonDecode(outbox.first['data_json'] as String) as Map<String, dynamic>;
    expect(tomb['deleted'], isTrue);
    expect(tomb['version'], 3);
    expect(await service.getLocal('task', 'task-1'), isNotNull);
    expect(await service.listLocal('task'), isEmpty);
  });

  test('push sends batches with idempotency, applies conflicts, clears outbox', () async {
    final store = InMemoryOfflineSyncStore();
    final pushBodies = <Map<String, dynamic>>[];
    final mockHttp = MockClient((req) async {
      expect(req.url.path, '/api/v1/sync/push');
      expect(req.headers['Authorization'], 'Bearer ${'a' * 32}');
      final body = jsonDecode(req.body) as Map<String, dynamic>;
      pushBodies.add(body);
      final changes = body['changes'] as List;
      final results = <Map<String, dynamic>>[];
      for (final raw in changes) {
        final change = raw as Map<String, dynamic>;
        final data = change['data'] as Map<String, dynamic>;
        final type = change['entity_type'] as String;
        final id = '${data['id'] ?? data['key']}';
        if (id == 'task-conflict') {
          results.add({
            'entity_type': type,
            'id': id,
            'status': 'conflict_server_wins',
            'version': 7,
            'record': {
              'id': id,
              'title': 'Server title',
              'status': 'pending',
              'version': 7,
              'device_id': 'server',
              'updated_at': '2026-12-28T00:00:00.000Z',
              'deleted': false,
            },
          });
        } else if (id == 'task-bad') {
          results.add({
            'entity_type': type,
            'id': id,
            'status': 'rejected',
            'error': 'bad',
          });
        } else {
          results.add({
            'entity_type': type,
            'id': id,
            'status': 'applied',
            'version': data['version'],
            'record': {...data, 'device_id': body['device_id']},
          });
        }
      }
      return http.Response(jsonEncode({'results': results}), 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final service = OfflineSyncService(apiClient: client, store: store);
    await service.saveLocalEntity(
      'task',
      {'id': 'task-ok', 'title': 'Ok', 'status': 'pending'},
      entityId: 'task-ok',
    );
    await service.saveLocalEntity(
      'task',
      {'id': 'task-conflict', 'title': 'Local title', 'status': 'pending'},
      entityId: 'task-conflict',
    );
    await service.saveLocalEntity(
      'task',
      {'id': 'task-bad', 'title': 'Bad', 'status': 'pending'},
      entityId: 'task-bad',
    );

    final result = await service.sync(pullOnly: false, pushOnly: true);
    expect(result.pushed, 1);
    expect(result.conflicts, 1);
    expect(result.rejected, 1);
    expect(pushBodies.length, 1);
    expect(pushBodies.first['changes'], hasLength(3));
    expect(pushBodies.first['idempotency_key'], startsWith('batch-'));

    expect(await store.listOutbox(), isEmpty);
    final conflictLocal = await store.getEntity('task', 'task-conflict');
    expect(conflictLocal!['title'], 'Server title');
    expect(conflictLocal['version'], 7);
    final badLocal = await store.getEntity('task', 'task-bad');
    expect(badLocal!['title'], 'Bad');
  });

  test('incremental pull persists cursor and resolves conflicts deterministically', () async {
    final store = InMemoryOfflineSyncStore();
    final seenSince = <String?>[];
    var call = 0;
    final mockHttp = MockClient((req) async {
      expect(req.url.path, '/api/v1/sync/pull');
      seenSince.add(req.url.queryParameters['since']);
      call += 1;
      if (call == 1) {
        return http.Response(
          jsonEncode({
            'next_cursor': 'c1',
            'has_more': false,
            'changes': [
              {
                'entity_type': 'message',
                'deleted': false,
                'data': {
                  'id': 'm1',
                  'conversation_id': 'c1',
                  'role': 'user',
                  'content': 'from pc',
                  'created_at': '2026-12-27T10:00:00.000Z',
                  'updated_at': '2026-12-27T10:00:00.000Z',
                  'version': 1,
                  'device_id': 'desktop',
                },
              },
              {
                'entity_type': 'preference',
                'deleted': false,
                'data': {
                  'key': 'theme',
                  'id': 'theme',
                  'value': 'dark',
                  'created_at': '2026-12-27T10:00:00.000Z',
                  'updated_at': '2026-12-27T10:00:00.000Z',
                  'version': 1,
                  'device_id': 'desktop',
                },
              },
            ],
          }),
          200,
        );
      }
      return http.Response(
        jsonEncode({
          'next_cursor': 'c2',
          'has_more': false,
          'changes': [
            {
              'entity_type': 'task',
              'deleted': false,
              'data': {
                'id': 't1',
                'title': 'New task',
                'status': 'pending',
                'created_at': '2026-12-27T11:00:00.000Z',
                'updated_at': '2026-12-27T11:00:00.000Z',
                'version': 1,
                'device_id': 'desktop',
              },
            },
            {
              // Older write must not overwrite newer local preference.
              'entity_type': 'preference',
              'deleted': false,
              'data': {
                'key': 'theme',
                'id': 'theme',
                'value': 'light',
                'created_at': '2026-12-27T09:00:00.000Z',
                'updated_at': '2026-12-27T09:00:00.000Z',
                'version': 1,
                'device_id': 'old-phone',
              },
            },
          ],
        }),
        200,
      );
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final service = OfflineSyncService(apiClient: client, store: store);

    final first = await service.sync(pullOnly: true);
    expect(first.pulled, 2);
    expect(first.cursor, 'c1');
    expect((await service.getLocal('message', 'm1'))!['content'], 'from pc');
    expect((await service.getLocal('preference', 'theme'))!['value'], 'dark');
    expect(await store.getMeta('sync_cursor'), 'c1');

    final second = await service.sync(pullOnly: true);
    expect(second.pulled, 2);
    expect(second.cursor, 'c2');
    expect(await store.getMeta('sync_cursor'), 'c2');
    expect((await service.getLocal('task', 't1'))!['title'], 'New task');
    expect((await service.getLocal('preference', 'theme'))!['value'], 'dark');
    expect(seenSince, [null, 'c1']);
  });

  test('tombstone pull deletes local entity and blocks stale local outbox', () async {
    final store = InMemoryOfflineSyncStore();
    final service = OfflineSyncService(
      apiClient: LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32),
      store: store,
    );
    await service.saveLocalEntity(
      'task',
      {
        'id': 't9',
        'title': 'Local',
        'status': 'pending',
        'updated_at': '2026-12-27T09:00:00.000Z',
      },
      entityId: 't9',
    );
    await service.cacheServerEntity('task', {
      'id': 't9',
      'version': 4,
      'device_id': 'server',
      'updated_at': '2026-12-28T00:00:00.000Z',
    }, deleted: true);
    final row = await service.getLocal('task', 't9');
    expect(isDeletedValue(row!['deleted']), isTrue);
    expect(await service.listLocal('task'), isEmpty);
    // Tombstone supersedes the queued stale update.
    expect(await store.listOutbox(), isEmpty);
  });
}
