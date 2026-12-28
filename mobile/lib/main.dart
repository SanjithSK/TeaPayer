import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'core/theme.dart';
import 'providers/app_providers.dart';
import 'screens/group_chat_screen.dart';
import 'screens/group_info_screen.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'screens/profile_screen.dart';
import 'screens/secondary_screens.dart';
import 'screens/split_screen.dart';
import 'widgets/common.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const ProviderScope(child: ChaiRoundApp()));
}

final routerProvider = Provider<GoRouter>((ref) {
  final auth = ref.watch(authProvider);
  return GoRouter(
    initialLocation: '/',
    redirect: (context, state) {
      if (auth.loading) return null;
      final onLogin = state.matchedLocation == '/login';
      if (!auth.isAuthenticated && !onLogin) return '/login';
      if (auth.isAuthenticated && onLogin) return '/';
      return null;
    },
    routes: [
      GoRoute(path: '/login', builder: (_, __) => const LoginScreen()),
      GoRoute(path: '/', builder: (_, __) => const HomeScreen()),
      GoRoute(path: '/profile', builder: (_, __) => const ProfileScreen()),
      GoRoute(
        path: '/groups/:code',
        builder: (_, s) => GroupChatScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/groups/:code/info',
        builder: (_, s) => GroupInfoScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/groups/:code/menu',
        builder: (_, s) => MenuScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/groups/:code/turns',
        builder: (_, s) => TurnsScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/groups/:code/dues',
        builder: (_, s) => DuesScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/groups/:code/history',
        builder: (_, s) => HistoryScreen(code: s.pathParameters['code']!),
      ),
      GoRoute(
        path: '/bills/:billId/split',
        builder: (_, s) => SplitScreen(billId: int.parse(s.pathParameters['billId']!)),
      ),
    ],
  );
});

class ChaiRoundApp extends ConsumerWidget {
  const ChaiRoundApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authProvider);
    final router = ref.watch(routerProvider);
    final themeMode = ref.watch(themeModeProvider);
    final onlineAsync = ref.watch(isOnlineProvider);
    final isOffline = onlineAsync.valueOrNull == false;

    if (auth.loading) {
      return MaterialApp(
        title: 'ChaiRound',
        theme: ChaiTheme.light(),
        darkTheme: ChaiTheme.dark(),
        themeMode: themeMode,
        home: const Scaffold(
          body: Center(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.coffee_rounded, size: 48, color: ChaiColors.orange),
                SizedBox(height: 12),
                CircularProgressIndicator(color: ChaiColors.orange),
              ],
            ),
          ),
        ),
      );
    }

    return MaterialApp.router(
      title: 'ChaiRound',
      debugShowCheckedModeBanner: false,
      theme: ChaiTheme.light(),
      darkTheme: ChaiTheme.dark(),
      themeMode: themeMode,
      routerConfig: router,
      builder: (context, child) {
        return Column(
          children: [
            if (isOffline) const OfflineBanner(),
            Expanded(child: child ?? const SizedBox.shrink()),
          ],
        );
      },
    );
  }
}
