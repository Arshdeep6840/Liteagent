import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';

import '../../core/api_client.dart';
import 'canonical_sync.dart';

class SyncCycleResult {
  final int pushed;
  final int pulled;
  final int conflicts;
  final int rejected;
  final String? cursor;
  final bool hadMore;

  const SyncCycleResult({
    this.pushed = 0,
    this.pulled = 0,
    this.conflicts = 0,
    this.rejected = 0,
    this.cursor,
    this.hadMore = false,
  });

  Map<String, dynamic> toJson() => {
        'pushed': pushed,
        'pulled': pulled,
        'conflicts': conflicts,
        'rejected': rejected,
        'cursor': cursor,
        'hadMore': hadMore,
      };
}

/// Offline-first sync engine for canonical entities. Background sync depends only
/// on HTTP + SQLite and never acquires the local LLM.
class OfflineSyncService {
  final LiteAgentApiClient apiClient;
  final OfflineSyncStore store;
  final int batchSize;
  String? _deviceId;

  OfflineSyncService({
    required this.apiClient,
    required this.store,
    this.batchSize = 50,
  });

  Future<String> deviceId() async {
    if (_deviceId != null) return _deviceId!;
    var stored = await store.getMeta('device_id');
    if (stored == null || stored.trim().isEmpty) {
      stored = 'device-${newStableId('m').split('-').skip(1).join('-')}';
      await store.setMeta('device_id', stored);
    }
    _deviceId = stored;
    return stored;
  }

  /// Save a local mutation (create/update/delete), bump version, and enqueue it
  /// in the durable outbox so it syncs when connectivity returns.
  Future<Map<String, dynamic>> saveLocalEntity(
    String entityType,
    Map<String, dynamic> fields, {
    String? entityId,
    bool deleted = false,
    bool enqueue = true,
  }) async {
    if (!syncEntityTypes.contains(entityType)) {
      throw ArgumentError('Unknown sync entity type: $entityType');
    }
    final did = await deviceId();
    final requestedId = (entityId ?? entityIdFor(entityType, fields)).trim();
    Map<String, dynamic>? existing;
    if (requestedId.isNotEmpty) {
      existing = await store.getEntity(entityType, requestedId);
    }
    final id = requestedId.isNotEmpty
        ? requestedId
        : newStableId(entityType == 'preference' ? 'pref' : entityType.substring(0, 3));
    final merged = <String, dynamic>{...?existing, ...fields};
    if (entityType == 'preference') {
      merged['key'] = id;
      merged['id'] = id;
    } else {
      merged['id'] = id;
    }
    merged['created_at'] = normalizeTimestamp(
      existing?['created_at'] ?? fields['created_at'] ?? nowIso(),
    );
    merged['updated_at'] = normalizeTimestamp(fields['updated_at'] ?? nowIso());
    final suppliedVersion = int.tryParse('${fields['version'] ?? ''}');
    final oldVersion = int.tryParse('${existing?['version'] ?? ''}') ?? 0;
    merged['version'] = oldVersion > 0 ? oldVersion + 1 : (suppliedVersion ?? 1);
    merged['device_id'] = (fields['device_id'] ?? did).toString();
    merged['deleted'] = deleted || isDeletedValue(fields['deleted']);
    final data = canonicalizeEntity(entityType, merged, fallbackId: id);
    await store.putEntity(entityType, id, data);
    if (enqueue) {
      await store.enqueueOutbox(
        entityType: entityType,
        entityId: id,
        data: data,
        deleted: isDeletedValue(data['deleted']),
        deviceId: did,
      );
    }
    return data;
  }

  Future<bool> deleteLocalEntity(String entityType, String entityId) async {
    final existing = await store.getEntity(entityType, entityId);
    if (existing == null || isDeletedValue(existing['deleted'])) return false;
    await saveLocalEntity(entityType, existing, entityId: entityId, deleted: true);
    return true;
  }

  Future<List<Map<String, dynamic>>> listLocal(
    String entityType, {
    bool includeDeleted = false,
  }) =>
      store.listEntities(entityType, includeDeleted: includeDeleted);

  Future<Map<String, dynamic>?> getLocal(String entityType, String entityId) =>
      store.getEntity(entityType, entityId);

  /// Cache a server-originated entity (e.g. fetched conversation history) without
  /// enqueueing an outbox change back to the Hub.
  Future<void> cacheServerEntity(
    String entityType,
    Map<String, dynamic> data, {
    bool deleted = false,
  }) async {
    await _applyIncoming({
      'entity_type': entityType,
      'data': data,
      'deleted': deleted,
    });
  }

  Future<SyncCycleResult> sync({
    bool pullOnly = false,
    bool pushOnly = false,
  }) async {
    var pushed = 0;
    var pulled = 0;
    var conflicts = 0;
    var rejected = 0;
    String? lastCursor;
    var hadMore = false;

    if (!pullOnly) {
      final pending = await store.listOutbox();
      for (var offset = 0; offset < pending.length; offset += batchSize) {
        final end = min(offset + batchSize, pending.length);
        final batch = pending.sublist(offset, end);
        final did = await deviceId();
        final changes = batch
            .map(
              (row) => {
                'entity_type': row['entity_type'],
                'data': jsonDecode(row['data_json'] as String),
                'deleted': row['deleted'] == 1 || row['deleted'] == true,
              },
            )
            .toList();
        final response = await apiClient.pushSync(
          deviceId: did,
          changes: changes,
          idempotencyKey: _idempotencyKey(did, batch),
        );
        final results = (response['results'] as List? ?? const [])
            .map((item) => Map<String, dynamic>.from(item as Map))
            .toList();
        for (var i = 0; i < batch.length; i++) {
          final row = batch[i];
          Map<String, dynamic>? result;
          if (i < results.length && results[i]['entity_type'] == row['entity_type']) {
            result = results[i];
          } else {
            for (final candidate in results) {
              if (candidate['entity_type'] == row['entity_type'] &&
                  '${candidate['id']}' == '${row['entity_id']}') {
                result = candidate;
                break;
              }
            }
          }
          final status = '${result?['status'] ?? 'applied'}';
          final entityType = '${row['entity_type']}';
          final entityId = '${row['entity_id']}';
          if (status == 'conflict_server_wins') {
            conflicts += 1;
            final record = result?['record'];
            if (record is Map && record.isNotEmpty) {
              await _storeServerRecord(
                entityType,
                Map<String, dynamic>.from(record),
                deleted: isDeletedValue(record['deleted']),
              );
            } else {
              await _applyIncoming({
                'entity_type': entityType,
                'data': {
                  'id': entityId,
                  'updated_at': result?['updated_at'] ?? nowIso(),
                  'version': result?['version'] ?? 1,
                  'deleted': true,
                },
                'deleted': true,
              });
            }
          } else if (status == 'rejected') {
            rejected += 1;
          } else {
            pushed += 1;
            final record = result?['record'];
            if (record is Map && record.isNotEmpty) {
              await _storeServerRecord(
                entityType,
                Map<String, dynamic>.from(record),
                deleted: isDeletedValue(record['deleted']),
              );
            }
          }
          await store.removeOutbox(row['seq'] as int);
        }
      }
    }

    if (!pushOnly) {
      var cursor = await store.getMeta('sync_cursor');
      var loops = 0;
      while (!pushOnly && loops < 100) {
        loops += 1;
        final response = await apiClient.pullSync(
          since: cursor,
          deviceId: await deviceId(),
        );
        final changes = (response['changes'] as List? ?? const [])
            .map((item) => Map<String, dynamic>.from(item as Map))
            .toList();
        for (final change in changes) {
          await _applyIncoming(change);
          pulled += 1;
        }
        final nextCursor = response['next_cursor']?.toString();
        if (nextCursor != null && nextCursor.isNotEmpty) {
          cursor = nextCursor;
          lastCursor = nextCursor;
          await store.setMeta('sync_cursor', nextCursor);
        }
        final more = response['has_more'] == true && changes.isNotEmpty;
        hadMore = more;
        if (!more || pullOnly) break;
      }
    }

    return SyncCycleResult(
      pushed: pushed,
      pulled: pulled,
      conflicts: conflicts,
      rejected: rejected,
      cursor: lastCursor,
      hadMore: hadMore,
    );
  }

  String _idempotencyKey(String deviceId, List<Map<String, dynamic>> batch) {
    final signature = batch
        .map(
          (row) =>
              '${row['seq']}:${row['entity_type']}:${row['entity_id']}:${row['data_json']}',
        )
        .join('|');
    final digest = sha256.convert(utf8.encode('$deviceId|$signature')).toString();
    return 'batch-${digest.substring(0, 32)}';
  }

  Future<void> _applyIncoming(Map<String, dynamic> change) async {
    final entityType = '${change['entity_type'] ?? ''}';
    if (!syncEntityTypes.contains(entityType)) return;
    final rawData = change['data'];
    if (rawData is! Map) return;
    final data = Map<String, dynamic>.from(rawData);
    final deleted = isDeletedValue(change['deleted']) || isDeletedValue(data['deleted']);
    final id = entityIdFor(entityType, data);
    if (id.isEmpty) return;

    final existing = await store.getEntity(entityType, id);
    if (deleted) {
      final tombstone = <String, dynamic>{
        ...?existing,
        ...data,
        'id': id,
        if (entityType == 'preference') 'key': id,
        'deleted': true,
        'updated_at': normalizeTimestamp(
          data['updated_at'] ?? change['updated_at'] ?? nowIso(),
        ),
        'device_id': (data['device_id'] ?? existing?['device_id'] ?? 'server').toString(),
        'version': data['version'] ?? existing?['version'] ?? 1,
        'created_at': normalizeTimestamp(
          existing?['created_at'] ?? data['created_at'] ?? data['updated_at'],
        ),
      };
      final canonicalTombstone = canonicalizeEntity(entityType, tombstone);
      if (existing == null || compareLww(existing, canonicalTombstone) > 0) {
        await store.putEntity(entityType, id, canonicalTombstone);
        await store.removeOutboxFor(entityType, id);
      }
      return;
    }

    final incoming = canonicalizeEntity(entityType, data);
    if (existing == null) {
      await store.putEntity(entityType, id, incoming);
      return;
    }
    if (compareLww(existing, incoming) > 0) {
      await store.putEntity(entityType, id, incoming);
      await store.removeOutboxFor(entityType, id);
    }
  }

  Future<void> _storeServerRecord(
    String entityType,
    Map<String, dynamic> record, {
    required bool deleted,
  }) async {
    final id = entityIdFor(entityType, record);
    if (id.isEmpty) return;
    final existing = await store.getEntity(entityType, id);
    final merged = <String, dynamic>{
      ...?existing,
      ...record,
      'id': id,
      if (entityType == 'preference') 'key': id,
      'created_at': normalizeTimestamp(
        existing?['created_at'] ?? record['created_at'] ?? record['updated_at'],
      ),
      'updated_at': normalizeTimestamp(
        record['updated_at'] ?? record['deleted_at'] ?? nowIso(),
      ),
      'deleted': deleted || isDeletedValue(record['deleted']),
    };
    final data = canonicalizeEntity(entityType, merged);
    await store.putEntity(entityType, id, data);
  }
}
