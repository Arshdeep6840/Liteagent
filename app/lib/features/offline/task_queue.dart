import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';

import '../../core/api_client.dart';

/// Local SQLite queue storing deferred Hub-only tasks while offline (FR-004).
class OfflineTaskQueue {
  Database? _db;

  Future<Database> _database() async {
    if (_db != null) return _db!;
    final dbDir = await getDatabasesPath();
    final path = p.join(dbDir, 'liteagent_offline_queue.db');
    _db = await openDatabase(
      path,
      version: 1,
      onCreate: (db, version) async {
        await db.execute('''
          CREATE TABLE IF NOT EXISTS pending_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL
          )
        ''');
      },
    );
    return _db!;
  }

  Future<int> enqueue({required String prompt, String? sessionId}) async {
    final db = await _database();
    return db.insert('pending_tasks', {
      'session_id': sessionId,
      'prompt': prompt,
      'status': 'queued',
      'created_at': DateTime.now().toUtc().toIso8601String(),
    });
  }

  Future<List<Map<String, dynamic>>> listPending() async {
    final db = await _database();
    return db.query(
      'pending_tasks',
      where: 'status = ?',
      whereArgs: ['queued'],
      orderBy: 'id ASC',
    );
  }

  /// Flushes queued tasks in FIFO order once Tailscale/LAN connectivity returns.
  Future<int> flushAll(LiteAgentApiClient apiClient) async {
    final db = await _database();
    final rows = await listPending();
    var flushed = 0;
    for (final row in rows) {
      final id = row['id'] as int;
      final prompt = row['prompt'] as String;
      final sessionId = row['session_id'] as String?;
      await db.update('pending_tasks', {'status': 'syncing'}, where: 'id = ?', whereArgs: [id]);
      try {
        await apiClient.streamChat(prompt: prompt, sessionId: sessionId).drain<void>();
        await db.delete('pending_tasks', where: 'id = ?', whereArgs: [id]);
        flushed += 1;
      } catch (_) {
        await db.update('pending_tasks', {'status': 'queued'}, where: 'id = ?', whereArgs: [id]);
        break;
      }
    }
    return flushed;
  }

  Future<void> close() async {
    await _db?.close();
    _db = null;
  }
}
