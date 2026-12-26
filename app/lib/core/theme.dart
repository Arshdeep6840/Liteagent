import 'package:flutter/material.dart';

/// Spacing, radius, and semantic color tokens for the Lite Agent design system.
class LiteAgentTokens {
  LiteAgentTokens._();

  // Spacing scale
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
  static const double xxl = 32;

  // Radii
  static const double radiusSm = 8;
  static const double radiusMd = 12;
  static const double radiusLg = 16;
  static const double radiusXl = 22;

  // Brand & semantic colors
  static const Color accent = Color(0xFF0EA5E9);
  static const Color accentStrong = Color(0xFF0284C7);
  static const Color success = Color(0xFF22C55E);
  static const Color warning = Color(0xFFF59E0B);
  static const Color danger = Color(0xFFEF4444);

  // Dark palette
  static const Color darkBg = Color(0xFF0B1120);
  static const Color darkSurface = Color(0xFF111827);
  static const Color darkSurfaceElevated = Color(0xFF1E293B);
  static const Color darkBorder = Color(0xFF263348);

  // Light palette
  static const Color lightBg = Color(0xFFF8FAFC);
  static const Color lightSurface = Color(0xFFFFFFFF);
  static const Color lightSurfaceElevated = Color(0xFFF1F5F9);
  static const Color lightBorder = Color(0xFFE2E8F0);
}

/// Global lightweight theme-mode controller (defaults to dark, toggleable to light/system).
class ThemeController extends ValueNotifier<ThemeMode> {
  ThemeController([super.initial = ThemeMode.dark]);

  void setMode(ThemeMode mode) => value = mode;
}

ThemeData buildLiteAgentDarkTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: LiteAgentTokens.accent,
    brightness: Brightness.dark,
  ).copyWith(
    primary: LiteAgentTokens.accent,
    surface: LiteAgentTokens.darkSurface,
    error: LiteAgentTokens.danger,
  );
  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.dark,
    colorScheme: scheme,
    scaffoldBackgroundColor: LiteAgentTokens.darkBg,
    appBarTheme: const AppBarTheme(
      backgroundColor: LiteAgentTokens.darkBg,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(
        fontSize: 18,
        fontWeight: FontWeight.w600,
        color: Color(0xFFF8FAFC),
        letterSpacing: -0.2,
      ),
    ),
    cardTheme: CardThemeData(
      color: LiteAgentTokens.darkSurface,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        side: const BorderSide(color: LiteAgentTokens.darkBorder),
      ),
    ),
    dividerTheme: const DividerThemeData(
      color: LiteAgentTokens.darkBorder,
      thickness: 1,
      space: 1,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: LiteAgentTokens.darkSurfaceElevated,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.darkBorder),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.darkBorder),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.accent, width: 1.4),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: LiteAgentTokens.darkSurface,
      indicatorColor: LiteAgentTokens.accent.withValues(alpha: 0.18),
      height: 66,
      labelTextStyle: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return TextStyle(
          fontSize: 12,
          fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
          color: selected ? LiteAgentTokens.accent : const Color(0xFF94A3B8),
        );
      }),
    ),
    iconButtonTheme: IconButtonThemeData(
      style: IconButton.styleFrom(minimumSize: const Size(44, 44)),
    ),
  );
}

ThemeData buildLiteAgentLightTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: LiteAgentTokens.accentStrong,
    brightness: Brightness.light,
  ).copyWith(
    primary: LiteAgentTokens.accentStrong,
    surface: LiteAgentTokens.lightSurface,
    error: LiteAgentTokens.danger,
  );
  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.light,
    colorScheme: scheme,
    scaffoldBackgroundColor: LiteAgentTokens.lightBg,
    appBarTheme: const AppBarTheme(
      backgroundColor: LiteAgentTokens.lightBg,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(
        fontSize: 18,
        fontWeight: FontWeight.w600,
        color: Color(0xFF0F172A),
        letterSpacing: -0.2,
      ),
    ),
    cardTheme: CardThemeData(
      color: LiteAgentTokens.lightSurface,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        side: const BorderSide(color: LiteAgentTokens.lightBorder),
      ),
    ),
    dividerTheme: const DividerThemeData(
      color: LiteAgentTokens.lightBorder,
      thickness: 1,
      space: 1,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: LiteAgentTokens.lightSurfaceElevated,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.lightBorder),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.lightBorder),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LiteAgentTokens.radiusLg),
        borderSide: const BorderSide(color: LiteAgentTokens.accentStrong, width: 1.4),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: LiteAgentTokens.lightSurface,
      indicatorColor: LiteAgentTokens.accentStrong.withValues(alpha: 0.14),
      height: 66,
      labelTextStyle: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return TextStyle(
          fontSize: 12,
          fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
          color: selected ? LiteAgentTokens.accentStrong : const Color(0xFF64748B),
        );
      }),
    ),
    iconButtonTheme: IconButtonThemeData(
      style: IconButton.styleFrom(minimumSize: const Size(44, 44)),
    ),
  );
}
