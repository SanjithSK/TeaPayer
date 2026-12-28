import 'package:intl/intl.dart';

String formatRs(dynamic value) {
  final n = double.tryParse(value?.toString() ?? '0') ?? 0;
  if (n == n.roundToDouble()) return 'Rs.${n.toInt()}';
  return 'Rs.${n.toStringAsFixed(2)}';
}

String formatTime12h(String? iso) {
  if (iso == null || iso.isEmpty) return '';
  try {
    final dt = DateTime.parse(iso).toLocal();
    return DateFormat('h:mm a').format(dt);
  } catch (_) {
    return '';
  }
}

String formatDateChip(String? isoDate) {
  if (isoDate == null || isoDate.isEmpty) return '';
  try {
    final dt = DateTime.parse(isoDate);
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    final d = DateTime(dt.year, dt.month, dt.day);
    final diff = today.difference(d).inDays;
    if (diff == 0) return 'Today';
    if (diff == 1) return 'Yesterday';
    return DateFormat('d MMM yyyy').format(d);
  } catch (_) {
    return isoDate;
  }
}

String formatRelativeDeadline(String? iso) {
  if (iso == null || iso.isEmpty) return '';
  try {
    final dt = DateTime.parse(iso).toLocal();
    final diff = dt.difference(DateTime.now());
    if (diff.isNegative) return 'Closing soon';
    if (diff.inMinutes < 1) return 'closes in <1 min';
    if (diff.inMinutes < 60) return 'closes in ${diff.inMinutes} min';
    final h = diff.inHours;
    final m = diff.inMinutes % 60;
    return m == 0 ? 'closes in ${h}h' : 'closes in ${h}h ${m}m';
  } catch (_) {
    return '';
  }
}
