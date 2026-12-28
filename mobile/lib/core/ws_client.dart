import 'dart:async';
import 'dart:convert';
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

  Future<void> _open() async {
    _cleanupSocket();
    final token = (await getToken()) ?? '';
    if (_disposed) return;

    try {
      final url = AppConfig.wsGroupUrl(groupCode, token);
      final channel = WebSocketChannel.connect(Uri.parse(url));
      _channel = channel;

      _sub = channel.stream.listen(
        (raw) {
          _retryMs = 1000;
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
    onStatus?.call(false);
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
    _retryTimer?.cancel();
    _cleanupSocket();
  }
}
