import 'package:flutter/material.dart';

class ChaiColors {
  // Light palette
  static const Color bgLight = Color(0xFFFFF8EC);
  static const Color surfaceLight = Color(0xFFFFFFFF);
  static const Color surfaceAltLight = Color(0xFFFBF1DD);
  static const Color textLight = Color(0xFF2B1A10);
  static const Color mutedLight = Color(0xFF6B5444);
  static const Color borderLight = Color(0xFFEADFCB);

  // Dark palette
  static const Color bgDark = Color(0xFF1C130D);
  static const Color surfaceDark = Color(0xFF271A12);
  static const Color surfaceAltDark = Color(0xFF332319);
  static const Color textDark = Color(0xFFFFF4E3);
  static const Color mutedDark = Color(0xFFCBBBA7);
  static const Color borderDark = Color(0xFF3A2A1F);

  // Brand accents
  static const Color chai = Color(0xFF7A4A2B);
  static const Color green = Color(0xFF2F7D5B);
  static const Color mustard = Color(0xFFF2B33D);
  static const Color orange = Color(0xFFE2672B);
  static const Color red = Color(0xFFC0392B);
}

class ChaiTheme {
  static ThemeData light() {
    final scheme = ColorScheme(
      brightness: Brightness.light,
      primary: ChaiColors.orange,
      onPrimary: ChaiColors.textLight,
      secondary: ChaiColors.green,
      onSecondary: ChaiColors.bgLight,
      tertiary: ChaiColors.mustard,
      onTertiary: ChaiColors.textLight,
      error: ChaiColors.red,
      onError: Colors.white,
      surface: ChaiColors.surfaceLight,
      onSurface: ChaiColors.textLight,
      surfaceContainerHighest: ChaiColors.surfaceAltLight,
      onSurfaceVariant: ChaiColors.mutedLight,
      outline: ChaiColors.borderLight,
      outlineVariant: ChaiColors.borderLight,
    );

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: ChaiColors.bgLight,
      appBarTheme: const AppBarTheme(
        backgroundColor: ChaiColors.surfaceLight,
        foregroundColor: ChaiColors.textLight,
        elevation: 0,
        scrolledUnderElevation: 1,
        centerTitle: false,
      ),
      cardTheme: CardThemeData(
        color: ChaiColors.surfaceLight,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: const BorderSide(color: ChaiColors.borderLight),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: ChaiColors.surfaceLight,
        contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.borderLight),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.borderLight),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.chai, width: 2),
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: ChaiColors.orange,
          foregroundColor: ChaiColors.textLight,
          minimumSize: const Size(44, 46),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: ChaiColors.textLight,
          minimumSize: const Size(44, 44),
          side: const BorderSide(color: ChaiColors.borderLight),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(fontWeight: FontWeight.w600),
        ),
      ),
      bottomNavigationBarTheme: const BottomNavigationBarThemeData(
        backgroundColor: ChaiColors.surfaceLight,
        selectedItemColor: ChaiColors.chai,
        unselectedItemColor: ChaiColors.mutedLight,
        type: BottomNavigationBarType.fixed,
      ),
    );
  }

  static ThemeData dark() {
    final scheme = ColorScheme(
      brightness: Brightness.dark,
      primary: ChaiColors.orange,
      onPrimary: ChaiColors.bgDark,
      secondary: ChaiColors.green,
      onSecondary: ChaiColors.textDark,
      tertiary: ChaiColors.mustard,
      onTertiary: ChaiColors.bgDark,
      error: Color(0xFFE05A47),
      onError: Colors.white,
      surface: ChaiColors.surfaceDark,
      onSurface: ChaiColors.textDark,
      surfaceContainerHighest: ChaiColors.surfaceAltDark,
      onSurfaceVariant: ChaiColors.mutedDark,
      outline: ChaiColors.borderDark,
      outlineVariant: ChaiColors.borderDark,
    );

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: ChaiColors.bgDark,
      appBarTheme: const AppBarTheme(
        backgroundColor: ChaiColors.surfaceDark,
        foregroundColor: ChaiColors.textDark,
        elevation: 0,
        scrolledUnderElevation: 1,
        centerTitle: false,
      ),
      cardTheme: CardThemeData(
        color: ChaiColors.surfaceDark,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: const BorderSide(color: ChaiColors.borderDark),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: ChaiColors.surfaceAltDark,
        contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.borderDark),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.borderDark),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: ChaiColors.mustard, width: 2),
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: ChaiColors.orange,
          foregroundColor: ChaiColors.bgDark,
          minimumSize: const Size(44, 46),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: ChaiColors.textDark,
          minimumSize: const Size(44, 44),
          side: const BorderSide(color: ChaiColors.borderDark),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(fontWeight: FontWeight.w600),
        ),
      ),
      bottomNavigationBarTheme: const BottomNavigationBarThemeData(
        backgroundColor: ChaiColors.surfaceDark,
        selectedItemColor: ChaiColors.mustard,
        unselectedItemColor: ChaiColors.mutedDark,
        type: BottomNavigationBarType.fixed,
      ),
    );
  }
}
