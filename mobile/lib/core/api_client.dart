import 'dart:async';
import 'package:dio/dio.dart';
import 'config.dart';
import 'storage.dart';

class ApiException implements Exception {
  final int statusCode;
  final String code;
  final String detail;
  final Map<String, dynamic> fields;

  ApiException({
    required this.statusCode,
    required this.code,
    required this.detail,
    this.fields = const {},
  });

  @override
  String toString() => detail;
}

class ApiClient {
  final TokenStorage storage;
  final Dio dio;
  final void Function()? onSessionExpired;
  Future<bool>? _refreshing;

  ApiClient({
    required this.storage,
    this.onSessionExpired,
  }) : dio = Dio(
          BaseOptions(
            baseUrl: AppConfig.normalizedBaseUrl,
            connectTimeout: const Duration(seconds: 15),
            receiveTimeout: const Duration(seconds: 20),
            headers: {'Accept': 'application/json'},
          ),
        ) {
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (options, handler) async {
          final token = await storage.getAccessToken();
          if (token != null && token.isNotEmpty) {
            options.headers['Authorization'] = 'Bearer $token';
          }
          handler.next(options);
        },
        onError: (err, handler) async {
          final status = err.response?.statusCode;
          final path = err.requestOptions.path;
          final alreadyRetried = err.requestOptions.extra['retried'] == true;
          final isAuthEndpoint = path.contains('/auth/token/refresh/') ||
              path.contains('/auth/email-code/') ||
              path.contains('/auth/google/');

          if (status == 401 && !alreadyRetried && !isAuthEndpoint) {
            final ok = await _tryRefresh();
            if (ok) {
              final token = await storage.getAccessToken();
              final req = err.requestOptions;
              req.extra['retried'] = true;
              if (token != null && token.isNotEmpty) {
                req.headers['Authorization'] = 'Bearer $token';
              }
              try {
                final retryRes = await dio.fetch(req);
                return handler.resolve(retryRes);
              } catch (e) {
                if (e is DioException) return handler.next(e);
              }
            } else {
              await storage.clearTokens();
              onSessionExpired?.call();
            }
          }
          handler.next(err);
        },
      ),
    );
  }

  Future<bool> _tryRefresh() {
    _refreshing ??= _doRefresh().whenComplete(() => _refreshing = null);
    return _refreshing!;
  }

  Future<bool> _doRefresh() async {
    final refresh = await storage.getRefreshToken();
    if (refresh == null || refresh.isEmpty) return false;
    try {
      final cleanDio = Dio(BaseOptions(baseUrl: AppConfig.normalizedBaseUrl));
      final res = await cleanDio.post(
        '/api/v1/auth/token/refresh/',
        data: {'refresh': refresh},
      );
      final data = res.data;
      if (data is Map && data['access'] is String) {
        await storage.saveTokens(
          access: data['access'] as String,
          refresh: (data['refresh'] as String?) ?? refresh,
        );
        return true;
      }
      return false;
    } catch (_) {
      return false;
    }
  }

  ApiException _parseError(DioException e) {
    final status = e.response?.statusCode ?? 0;
    final data = e.response?.data;
    if (data is Map) {
      return ApiException(
        statusCode: status,
        code: (data['code'] ?? 'error').toString(),
        detail: (data['detail'] ?? 'Something went wrong.').toString(),
        fields: data['fields'] is Map ? Map<String, dynamic>.from(data['fields'] as Map) : const {},
      );
    }
    if (e.type == DioExceptionType.connectionTimeout ||
        e.type == DioExceptionType.receiveTimeout ||
        e.type == DioExceptionType.connectionError) {
      return ApiException(
        statusCode: 0,
        code: 'network_error',
        detail: 'Check your internet connection and try again.',
      );
    }
    return ApiException(
      statusCode: status,
      code: 'error',
      detail: e.message ?? 'Request failed.',
    );
  }

  Future<dynamic> get(String path, {Map<String, dynamic>? queryParameters}) async {
    try {
      final res = await dio.get(path, queryParameters: queryParameters);
      return res.data;
    } on DioException catch (e) {
      throw _parseError(e);
    }
  }

  Future<dynamic> post(String path, {dynamic data}) async {
    try {
      final res = await dio.post(path, data: data);
      return res.data;
    } on DioException catch (e) {
      throw _parseError(e);
    }
  }

  Future<dynamic> patch(String path, {dynamic data}) async {
    try {
      final res = await dio.patch(path, data: data);
      return res.data;
    } on DioException catch (e) {
      throw _parseError(e);
    }
  }

  Future<dynamic> delete(String path, {dynamic data}) async {
    try {
      final res = await dio.delete(path, data: data);
      return res.data;
    } on DioException catch (e) {
      throw _parseError(e);
    }
  }

  Future<dynamic> uploadFile(String path, {required String field, required String filePath}) async {
    try {
      final form = FormData.fromMap({
        field: await MultipartFile.fromFile(filePath),
      });
      final res = await dio.post(path, data: form);
      return res.data;
    } on DioException catch (e) {
      throw _parseError(e);
    }
  }
}
