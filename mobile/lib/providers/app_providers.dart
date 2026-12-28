import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/api_client.dart';
import '../core/storage.dart';

final tokenStorageProvider = Provider<TokenStorage>((ref) => TokenStorage());

final themeModeProvider = StateNotifierProvider<ThemeModeNotifier, ThemeMode>((ref) {
  return ThemeModeNotifier(ref.watch(tokenStorageProvider));
});

class ThemeModeNotifier extends StateNotifier<ThemeMode> {
  final TokenStorage _storage;
  ThemeModeNotifier(this._storage) : super(ThemeMode.system) {
    _load();
  }

  Future<void> _load() async {
    final saved = await _storage.getThemeMode();
    if (saved == 'light') {
      state = ThemeMode.light;
    } else if (saved == 'dark') {
      state = ThemeMode.dark;
    } else {
      state = ThemeMode.system;
    }
  }

  Future<void> setMode(ThemeMode mode) async {
    state = mode;
    await _storage.setThemeMode(
      mode == ThemeMode.light ? 'light' : (mode == ThemeMode.dark ? 'dark' : 'system'),
    );
  }
}

final isOnlineProvider = StreamProvider<bool>((ref) {
  return Connectivity().onConnectivityChanged.map(
        (results) => results.any((r) => r != ConnectivityResult.none),
      );
});

class AuthState {
  final bool loading;
  final Map<String, dynamic>? user;

  const AuthState({this.loading = true, this.user});

  bool get isAuthenticated => user != null;
  int? get userId => user?['id'] as int?;
  String get displayName => (user?['display_name'] ?? user?['email'] ?? 'User').toString();
  String get email => (user?['email'] ?? '').toString();
}

final Provider<ApiClient> apiClientProvider = Provider<ApiClient>((ref) {
  return ApiClient(
    storage: ref.watch(tokenStorageProvider),
    onSessionExpired: () {
      ref.read(authProvider.notifier).forceSignedOut();
    },
  );
});

final StateNotifierProvider<AuthNotifier, AuthState> authProvider =
    StateNotifierProvider<AuthNotifier, AuthState>((ref) {
  return AuthNotifier(
    api: ref.watch(apiClientProvider),
    storage: ref.watch(tokenStorageProvider),
  );
});

class AuthNotifier extends StateNotifier<AuthState> {
  final ApiClient api;
  final TokenStorage storage;

  AuthNotifier({required this.api, required this.storage}) : super(const AuthState(loading: true)) {
    bootstrap();
  }

  Future<void> bootstrap() async {
    final token = await storage.getAccessToken();
    if (token == null || token.isEmpty) {
      state = const AuthState(loading: false, user: null);
      return;
    }
    try {
      final res = await api.get('/api/v1/auth/session/');
      if (res is Map && res['user'] is Map) {
        state = AuthState(loading: false, user: Map<String, dynamic>.from(res['user'] as Map));
        return;
      }
    } catch (_) {}
    state = const AuthState(loading: false, user: null);
  }

  Future<void> saveAuthResponse(Map<String, dynamic> data) async {
    final tokens = data['tokens'];
    if (tokens is Map && tokens['access'] is String && tokens['refresh'] is String) {
      await storage.saveTokens(
        access: tokens['access'] as String,
        refresh: tokens['refresh'] as String,
      );
    }
    final u = data['user'];
    state = AuthState(
      loading: false,
      user: u is Map ? Map<String, dynamic>.from(u) : null,
    );
  }

  void updateUser(Map<String, dynamic> user) {
    state = AuthState(loading: false, user: user);
  }

  Future<void> logout() async {
    try {
      await api.post('/api/v1/auth/logout/');
    } catch (_) {}
    await storage.clearTokens();
    state = const AuthState(loading: false, user: null);
  }

  void forceSignedOut() {
    state = const AuthState(loading: false, user: null);
  }
}
