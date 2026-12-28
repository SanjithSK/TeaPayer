class AppConfig {
  /// Override at build time:
  /// flutter build apk --release --dart-define=API_BASE_URL=https://chairound.69.62.82.206.sslip.io
  static const String baseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'https://chairound.69.62.82.206.sslip.io',
  );

  static const String googleServerClientId = String.fromEnvironment(
    'GOOGLE_SERVER_CLIENT_ID',
    defaultValue: '',
  );

  static const String googleIosClientId = String.fromEnvironment(
    'GOOGLE_IOS_CLIENT_ID',
    defaultValue: '',
  );

  static String get normalizedBaseUrl =>
      baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

  static String resolveUrl(String? path) {
    if (path == null || path.isEmpty) return '';
    if (path.startsWith('http://') || path.startsWith('https://')) return path;
    final p = path.startsWith('/') ? path : '/$path';
    return '$normalizedBaseUrl$p';
  }

  static String wsGroupUrl(String code, String token) {
    final uri = Uri.parse(normalizedBaseUrl);
    final scheme = uri.scheme == 'https' ? 'wss' : 'ws';
    final portPart = uri.hasPort ? ':${uri.port}' : '';
    final q = token.isNotEmpty ? '?token=${Uri.encodeQueryComponent(token)}' : '';
    return '$scheme://${uri.host}$portPart/ws/groups/${code.toUpperCase()}/$q';
  }
}
