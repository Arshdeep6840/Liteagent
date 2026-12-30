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

  // Brand & semantic colors (obsidian-cobalt glass palette)
  static const Color accent = Color(0xFF3B82F6);
  static const Color accentStrong = Color(0xFF2563EB);
  static const Color accentPeriwinkle = Color(0xFF6366F1);
  static const Color accentGlow = Color(0xFF60A5FA);
  static const Color success = Color(0xFF22C55E);
  static const Color warning = Color(0xFFF59E0B);
  static const Color danger = Color(0xFFEF4444);

  // Dark palette — obsidian-cobalt atmospheric glass (matches ChatScreen)
  static const Color darkBg = Color(0xFF050811);
  static const Color darkSurface = Color(0xFF0D1428);
  static const Color darkSurfaceElevated = Color(0xFF131D38);
  static const Color darkBorder = Color(0xFF23325A);

  /// Signature glossy purple-blue-cyan gradient matching LiteAgent mobile design.
  static const LinearGradient orbGradient = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [Color(0xFF7C3AED), Color(0xFF3B82F6), Color(0xFF22D3EE)],
  );

  /// Soft frosted lavender-white glass surface for home/chat cards.
  static const LinearGradient lavenderCardGradient = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [Color(0xF0F4F6FF), Color(0xE8E9ECFF), Color(0xE6E0F2FF)],
  );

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
      backgroundColor: Colors.transparent,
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
      backgroundColor: const Color(0xFF070C1A),
      indicatorColor: LiteAgentTokens.accent.withValues(alpha: 0.22),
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
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: const Color(0xFF070C1A),
      indicatorColor: LiteAgentTokens.accent.withValues(alpha: 0.22),
      selectedIconTheme: const IconThemeData(color: LiteAgentTokens.accent),
      unselectedIconTheme: const IconThemeData(color: Color(0xFF94A3B8)),
      selectedLabelTextStyle: const TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w600,
        color: LiteAgentTokens.accent,
      ),
      unselectedLabelTextStyle: const TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w500,
        color: Color(0xFF94A3B8),
      ),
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
