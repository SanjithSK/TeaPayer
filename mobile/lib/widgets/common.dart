import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../core/config.dart';
import '../core/theme.dart';

class ChaiAvatar extends StatelessWidget {
  final String name;
  final String? imageUrl;
  final double radius;
  final Color? bgColor;
  final Color? fgColor;

  const ChaiAvatar({
    super.key,
    required this.name,
    this.imageUrl,
    this.radius = 20,
    this.bgColor,
    this.fgColor,
  });

  @override
  Widget build(BuildContext context) {
    final resolved = AppConfig.resolveUrl(imageUrl);
    final initial = name.trim().isNotEmpty ? name.trim()[0].toUpperCase() : '?';
    if (resolved.isNotEmpty) {
      return CircleAvatar(
        radius: radius,
        backgroundColor: Theme.of(context).colorScheme.surfaceContainerHighest,
        backgroundImage: NetworkImage(resolved),
        onBackgroundImageError: (_, __) {},
      );
    }
    return CircleAvatar(
      radius: radius,
      backgroundColor: bgColor ?? ChaiColors.mustard,
      child: Text(
        initial,
        style: TextStyle(
          color: fgColor ?? ChaiColors.textLight,
          fontWeight: FontWeight.w800,
          fontSize: radius * 0.85,
        ),
      ),
    );
  }
}

class OfflineBanner extends StatelessWidget {
  const OfflineBanner({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      color: ChaiColors.red,
      padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 12),
      child: const SafeArea(
        bottom: false,
        child: Text(
          'You are offline. Changes will retry when reconnected.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 12),
        ),
      ),
    );
  }
}

class EmptyState extends StatelessWidget {
  final IconData icon;
  final String title;
  final String message;
  final Widget? action;

  const EmptyState({
    super.key,
    required this.icon,
    required this.title,
    required this.message,
    this.action,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 60,
              height: 60,
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerHighest,
                borderRadius: BorderRadius.circular(18),
                border: Border.all(color: theme.colorScheme.outline),
              ),
              child: Icon(icon, size: 30, color: ChaiColors.chai),
            ),
            const SizedBox(height: 14),
            Text(title, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            const SizedBox(height: 6),
            Text(
              message,
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.onSurfaceVariant),
            ),
            if (action != null) ...[
              const SizedBox(height: 16),
              action!,
            ],
          ],
        ),
      ),
    );
  }
}

class ErrorState extends StatelessWidget {
  final String message;
  final VoidCallback onRetry;

  const ErrorState({super.key, required this.message, required this.onRetry});

  @override
  Widget build(BuildContext context) {
    return EmptyState(
      icon: Icons.wifi_off_rounded,
      title: 'Something went wrong',
      message: message,
      action: FilledButton.icon(
        onPressed: onRetry,
        icon: const Icon(Icons.refresh),
        label: const Text('Retry'),
      ),
    );
  }
}

class LoadingSkeleton extends StatelessWidget {
  final int count;
  const LoadingSkeleton({super.key, this.count = 4});

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.surfaceContainerHighest;
    return ListView.separated(
      padding: const EdgeInsets.all(16),
      itemCount: count,
      separatorBuilder: (_, __) => const SizedBox(height: 12),
      itemBuilder: (_, __) => Container(
        height: 82,
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(14),
        ),
      ),
    );
  }
}

/// Live animated payer spinner wheel modal triggered by WebSocket `payer_picked` events.
Future<void> showSpinnerWheelDialog(BuildContext context, Map<String, dynamic> spinnerData) {
  return showDialog<void>(
    context: context,
    barrierDismissible: false,
    builder: (ctx) => _SpinnerWheelDialog(spinnerData: spinnerData),
  );
}

class _SpinnerWheelDialog extends StatefulWidget {
  final Map<String, dynamic> spinnerData;
  const _SpinnerWheelDialog({required this.spinnerData});

  @override
  State<_SpinnerWheelDialog> createState() => _SpinnerWheelDialogState();
}

class _SpinnerWheelDialogState extends State<_SpinnerWheelDialog>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  late final Animation<double> _anim;
  late final List<Map<String, dynamic>> _candidates;
  late final double _targetAngle;
  late final String _winnerName;
  bool _done = false;

  @override
  void initState() {
    super.initState();
    final raw = widget.spinnerData['candidates'];
    _candidates = raw is List
        ? raw.map((e) => Map<String, dynamic>.from(e as Map)).toList()
        : <Map<String, dynamic>>[];
    final n = math.max(1, _candidates.length);
    final sliceRad = (2 * math.pi) / n;
    final winnerIdx = (widget.spinnerData['winner_index'] as num?)?.toInt() ?? 0;
    final extraRot = (widget.spinnerData['extra_rotations'] as num?)?.toDouble() ?? 5.0;
    final offset = (widget.spinnerData['slice_offset'] as num?)?.toDouble() ?? 0.5;
    _targetAngle = (2 * math.pi * extraRot) - (winnerIdx * sliceRad + sliceRad * offset);
    _winnerName = (widget.spinnerData['winner_name'] ??
            (_candidates.isNotEmpty ? _candidates[winnerIdx.clamp(0, n - 1)]['name'] : ''))
        .toString();

    final ms = (widget.spinnerData['duration_ms'] as num?)?.toInt() ?? 4000;
    _ctrl = AnimationController(vsync: this, duration: Duration(milliseconds: ms));
    _anim = CurvedAnimation(parent: _ctrl, curve: Curves.easeOutQuart);
    _ctrl.addStatusListener((status) {
      if (status == AnimationStatus.completed && mounted) {
        setState(() => _done = true);
        Future.delayed(const Duration(milliseconds: 1500), () {
          if (mounted) Navigator.of(context).pop();
        });
      }
    });
    _ctrl.forward();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Dialog(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              _done ? 'Payer selected!' : 'Spinning for payer!',
              style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w800),
            ),
            const SizedBox(height: 16),
            SizedBox(
              width: 240,
              height: 240,
              child: AnimatedBuilder(
                animation: _anim,
                builder: (_, __) => CustomPaint(
                  painter: _WheelPainter(
                    candidates: _candidates,
                    angleRad: _targetAngle * _anim.value,
                  ),
                ),
              ),
            ),
            const SizedBox(height: 14),
            if (_done)
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 14),
                decoration: BoxDecoration(
                  color: ChaiColors.mustard,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  '$_winnerName pays today!',
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: ChaiColors.textLight,
                    fontWeight: FontWeight.w800,
                    fontSize: 17,
                  ),
                ),
              )
            else
              Text(
                'Only unpaid members in this round are on the wheel.',
                textAlign: TextAlign.center,
                style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.onSurfaceVariant),
              ),
          ],
        ),
      ),
    );
  }
}

class _WheelPainter extends CustomPainter {
  final List<Map<String, dynamic>> candidates;
  final double angleRad;

  _WheelPainter({required this.candidates, required this.angleRad});

  @override
  void paint(Canvas canvas, Size size) {
    if (candidates.isEmpty) return;
    final cx = size.width / 2;
    final cy = size.height / 2;
    final r = cx - 10;
    final center = Offset(cx, cy);
    final colors = [
      ChaiColors.orange,
      ChaiColors.mustard,
      ChaiColors.green,
      ChaiColors.chai,
      ChaiColors.red,
    ];
    final n = candidates.length;
    final slice = (2 * math.pi) / n;

    canvas.drawCircle(center, r + 4, Paint()..color = ChaiColors.textLight);

    canvas.save();
    canvas.translate(cx, cy);
    canvas.rotate(angleRad);

    for (var i = 0; i < n; i++) {
      final start = i * slice - math.pi / 2;
      final bg = colors[i % colors.length];
      final paint = Paint()..color = bg;
      canvas.drawArc(
        Rect.fromCircle(center: Offset.zero, radius: r),
        start,
        slice,
        true,
        paint,
      );
      canvas.drawArc(
        Rect.fromCircle(center: Offset.zero, radius: r),
        start,
        slice,
        true,
        Paint()
          ..color = ChaiColors.bgLight
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2,
      );

      canvas.save();
      canvas.rotate(start + slice / 2);
      final raw = (candidates[i]['name'] ?? '?').toString();
      final label = raw.length > 12 ? '${raw.substring(0, 11)}…' : raw;
      final tp = TextPainter(
        text: TextSpan(
          text: label,
          style: TextStyle(
            color: bg == ChaiColors.mustard ? ChaiColors.textLight : ChaiColors.bgLight,
            fontWeight: FontWeight.w800,
            fontSize: 12,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(r - tp.width - 12, -tp.height / 2));
      canvas.restore();
    }

    canvas.drawCircle(Offset.zero, 14, Paint()..color = ChaiColors.bgLight);
    canvas.drawCircle(
      Offset.zero,
      14,
      Paint()
        ..color = ChaiColors.textLight
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2.5,
    );
    canvas.restore();

    // Pointer triangle at top
    final pointer = Path()
      ..moveTo(cx - 10, 0)
      ..lineTo(cx + 10, 0)
      ..lineTo(cx, 18)
      ..close();
    canvas.drawPath(pointer, Paint()..color = ChaiColors.textLight);
  }

  @override
  bool shouldRepaint(covariant _WheelPainter oldDelegate) =>
      oldDelegate.angleRad != angleRad || oldDelegate.candidates != candidates;
}
