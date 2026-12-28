import 'dart:async';
import 'dart:convert';
import 'package:web_socket_channel/io.dart';
import 'package:web_socket_channel/web_socket_channel.dart';
import 'config.dart';

class GroupWebSocketClient {
  final String groupCode;
  final Future<String?> Function() getToken;
  final void Function(Map<String, dynamic> msg) onMessage;
  final void Function(bool connected)? onStatus;

  WebSocketChannel? _channel;
  StreamSubscription? _sub;
  Timer? _pingTimer;
  Timer? _retryTimer;
  Timer? _offlineBannerTimer;
  bool _disposed = false;
  int _retryMs = 1000;

  GroupWebSocketClient({
    required this.groupCode,
    required this.getToken,
    required this.onMessage,
    this.onStatus,
  });

  void connect() {
    if (_disposed) return;
    _open();
  }

  void _scheduleOfflineBanner() {
    if (_disposed || _offlineBannerTimer != null) return;
    // Wait 3s before flashing the red banner so quick reconnects stay quiet
    _offlineBannerTimer = Timer(const Duration(seconds: 3), () {
      _offlineBannerTimer = null;
      if (!_disposed && _channel == null) {
        onStatus?.call(false);
      }
    });
  }

  void _clearOfflineBanner() {
    _offlineBannerTimer?.cancel();
    _offlineBannerTimer = null;
  }

  Future<void> _open() async {
    _cleanupSocket();
    final token = (await getToken()) ?? '';
    if (_disposed) return;

    try {
      final url = AppConfig.wsGroupUrl(groupCode, token);
      final channel = IOWebSocketChannel.connect(
        Uri.parse(url),
        headers: {'Origin': AppConfig.normalizedBaseUrl},
        pingInterval: const Duration(seconds: 25),
      );
      _channel = channel;

      _sub = channel.stream.listen(
        (raw) {
          _retryMs = 1000;
          _clearOfflineBanner();
          onStatus?.call(true);
          try {
            final map = jsonDecode(raw.toString());
            if (map is Map<String, dynamic>) {
              if (map['type'] == 'pong') return;
              onMessage(map);
            }
          } catch (_) {}
        },
        onDone: _scheduleReconnect,
        onError: (_) => _scheduleReconnect(),
        cancelOnError: true,
      );

      _clearOfflineBanner();
      onStatus?.call(true);
      _pingTimer = Timer.periodic(const Duration(seconds: 25), (_) {
        try {
          _channel?.sink.add(jsonEncode({'type': 'ping'}));
        } catch (_) {}
      });
    } catch (_) {
      _scheduleReconnect();
    }
  }

  void _scheduleReconnect() {
    if (_disposed) return;
    _cleanupSocket();
    _scheduleOfflineBanner();
    _retryTimer?.cancel();
    _retryTimer = Timer(Duration(milliseconds: _retryMs), () {
      _retryMs = (_retryMs * 2).clamp(1000, 10000);
      _open();
    });
  }

  void _cleanupSocket() {
    _pingTimer?.cancel();
    _pingTimer = null;
    _sub?.cancel();
    _sub = null;
    _channel?.sink.close();
    _channel = null;
  }

  void dispose() {
    _disposed = true;
    _clearOfflineBanner();
    _retryTimer?.cancel();
    _cleanupSocket();
  }
}
