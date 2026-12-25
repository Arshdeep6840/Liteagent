import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Stores the Hub URL and Bearer token in OS Keystore / Keychain / libsecret.
///
/// Uses default AndroidOptions() (RSA-OAEP + AES-GCM KeyStore) and never
/// enables the deprecated encryptedSharedPreferences option.
class SecureConfigStore {
  static const _hubUrlKey = 'liteagent_hub_url';
  static const _tokenKey = 'liteagent_api_token';

  final FlutterSecureStorage _storage;

  const SecureConfigStore({FlutterSecureStorage? storage})
      : _storage = storage ??
            const FlutterSecureStorage(
              aOptions: AndroidOptions(),
            );

  Future<String> loadHubUrl() async {
    return (await _storage.read(key: _hubUrlKey)) ?? 'http://127.0.0.1:8000';
  }

  Future<String?> loadApiToken() async {
    return _storage.read(key: _tokenKey);
  }

  Future<void> saveConfig({required String hubUrl, required String apiToken}) async {
    await _storage.write(key: _hubUrlKey, value: hubUrl.trim());
    await _storage.write(key: _tokenKey, value: apiToken.trim());
  }
}
