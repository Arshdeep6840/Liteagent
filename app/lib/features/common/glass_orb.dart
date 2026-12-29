import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Atmospheric midnight-blue / obsidian backdrop inspired by modern glossy AI
/// assistants, gracefully adapting for light mode as well.
class LiteAgentAtmosphericBackdrop extends StatelessWidget {
  final Widget child;
  final Alignment glowCenter;
  final Color? accentOverride;

  const LiteAgentAtmosphericBackdrop({
    super.key,
    required this.child,
    this.glowCenter = const Alignment(0, -0.35),
    this.accentOverride,
  });

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = accentOverride ?? const Color(0xFF1D6CE0);

    return DecoratedBox(
      decoration: BoxDecoration(
        color: isDark ? const Color(0xFF050811) : const Color(0xFFF3F6FC),
        gradient: RadialGradient(
          center: glowCenter,
          radius: 1.05,
          colors: isDark
              ? [
                  accent.withValues(alpha: 0.34),
                  const Color(0xFF091B3A).withValues(alpha: 0.72),
                  const Color(0xFF050811),
                ]
              : [
                  accent.withValues(alpha: 0.14),
                  const Color(0xFFE5EEFB),
                  const Color(0xFFF6F8FC),
                ],
          stops: const [0.0, 0.44, 1.0],
        ),
      ),
      child: child,
    );
  }
}

/// Sleek glossy translucent circle button used in top bars (`<`, `⋯`, `Mic`).
class GlassCircleButton extends StatelessWidget {
  final IconData icon;
  final String tooltip;
  final VoidCallback? onTap;
  final double size;
  final Color? iconColor;
  final Widget? child;

  const GlassCircleButton({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.onTap,
    this.size = 40,
    this.iconColor,
    this.child,
  });

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Tooltip(
      message: tooltip,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onTap,
          customBorder: const CircleBorder(),
          child: Container(
            width: size,
            height: size,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: isDark
                  ? Colors.white.withValues(alpha: 0.06)
                  : Colors.black.withValues(alpha: 0.045),
              border: Border.all(
                color: isDark
                    ? Colors.white.withValues(alpha: 0.14)
                    : Colors.black.withValues(alpha: 0.10),
              ),
            ),
            alignment: Alignment.center,
            child: child ??
                Icon(
                  icon,
                  size: size * 0.48,
                  color: iconColor ?? (isDark ? Colors.white : const Color(0xFF0F172A)),
                ),
          ),
        ),
      ),
    );
  }
}

/// Glossy 3D iridescent glass sphere orb drawn purely with [CustomPainter]
/// (zero heavy bitmap assets, crisp at any resolution, GPU-friendly).
class LiteAgentGlassOrb extends StatefulWidget {
  final double size;
  final bool showRings;
  final bool animate;
  final Color primaryColor;
  final Color secondaryColor;
  final Color highlightColor;
  final double pulseLevel;

  const LiteAgentGlassOrb({
    super.key,
    this.size = 136,
    this.showRings = false,
    this.animate = true,
    this.primaryColor = const Color(0xFF2B7FFF),
    this.secondaryColor = const Color(0xFF6366F1),
    this.highlightColor = const Color(0xFF7DD3FC),
    this.pulseLevel = 0.0,
  });

  @override
  State<LiteAgentGlassOrb> createState() => _LiteAgentGlassOrbState();
}

class _LiteAgentGlassOrbState extends State<LiteAgentGlassOrb>
    with SingleTickerProviderStateMixin {
  AnimationController? _ctrl;

  @override
  void initState() {
    super.initState();
    if (widget.animate) {
      _ctrl = AnimationController(
        vsync: this,
        duration: const Duration(seconds: 7),
      )..repeat();
    }
  }

  @override
  void didUpdateWidget(covariant LiteAgentGlassOrb oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.animate && _ctrl == null) {
      _ctrl = AnimationController(
        vsync: this,
        duration: const Duration(seconds: 7),
      )..repeat();
    } else if (!widget.animate && _ctrl != null) {
      _ctrl?.dispose();
      _ctrl = null;
    }
  }

  @override
  void dispose() {
    _ctrl?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final outerSize = widget.showRings ? widget.size * 1.48 : widget.size;
    final ctrl = _ctrl;
    if (ctrl == null) {
      return SizedBox(
        width: outerSize,
        height: outerSize,
        child: CustomPaint(
          painter: _GlassOrbPainter(
            orbSize: widget.size,
            phase: 0.4,
            showRings: widget.showRings,
            primaryColor: widget.primaryColor,
            secondaryColor: widget.secondaryColor,
            highlightColor: widget.highlightColor,
            pulseLevel: widget.pulseLevel,
          ),
        ),
      );
    }
    return RepaintBoundary(
      child: AnimatedBuilder(
        animation: ctrl,
        builder: (_, __) {
          final phase = ctrl.value * 2 * math.pi;
          return SizedBox(
            width: outerSize,
            height: outerSize,
            child: CustomPaint(
              painter: _GlassOrbPainter(
                orbSize: widget.size,
                phase: phase,
                showRings: widget.showRings,
                primaryColor: widget.primaryColor,
                secondaryColor: widget.secondaryColor,
                highlightColor: widget.highlightColor,
                pulseLevel: widget.pulseLevel,
              ),
            ),
          );
        },
      ),
    );
  }
}

class _GlassOrbPainter extends CustomPainter {
  final double orbSize;
  final double phase;
  final bool showRings;
  final Color primaryColor;
  final Color secondaryColor;
  final Color highlightColor;
  final double pulseLevel;

  const _GlassOrbPainter({
    required this.orbSize,
    required this.phase,
    required this.showRings,
    required this.primaryColor,
    required this.secondaryColor,
    required this.highlightColor,
    required this.pulseLevel,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final breathe = math.sin(phase) * 0.025 + pulseLevel.clamp(0.0, 1.0) * 0.09;
    final radius = (orbSize / 2) * (1.0 + breathe);

    // Outer ambient cobalt glow
    final glowPaint = Paint()
      ..shader = RadialGradient(
        colors: [
          primaryColor.withValues(alpha: 0.48),
          secondaryColor.withValues(alpha: 0.16),
          Colors.transparent,
        ],
        stops: const [0.25, 0.62, 1.0],
      ).createShader(Rect.fromCircle(center: center, radius: radius * 1.65));
    canvas.drawCircle(center, radius * 1.65, glowPaint);

    // Optional concentric glass halo rings
    if (showRings) {
      final ringOuter = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.2
        ..color = highlightColor.withValues(alpha: 0.22 + 0.08 * math.sin(phase));
      final ringInner = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.3
        ..color = highlightColor.withValues(alpha: 0.36 + 0.10 * math.cos(phase));
      canvas.drawCircle(center, radius * 1.38 + math.sin(phase) * 2.5, ringOuter);
      canvas.drawCircle(center, radius * 1.18 + math.cos(phase) * 2.0, ringInner);
    }

    // Clip interior for iridescent fluid swirl
    final orbRect = Rect.fromCircle(center: center, radius: radius);
    canvas.save();
    canvas.clipPath(Path()..addOval(orbRect));

    // Deep glossy core sphere gradient
    final basePaint = Paint()
      ..shader = RadialGradient(
        center: const Alignment(-0.28, -0.35),
        radius: 1.05,
        colors: [
          highlightColor,
          primaryColor,
          Color.lerp(primaryColor, secondaryColor, 0.55)!,
          const Color(0xFF0A2463),
        ],
        stops: const [0.0, 0.38, 0.72, 1.0],
      ).createShader(orbRect);
    canvas.drawCircle(center, radius, basePaint);

    // Swirling fluid lobes inside the glass sphere
    final lobe1 = Offset(
      center.dx + math.cos(phase) * radius * 0.28,
      center.dy + math.sin(phase * 1.3) * radius * 0.24,
    );
    canvas.drawCircle(
      lobe1,
      radius * 0.62,
      Paint()
        ..shader = RadialGradient(
          colors: [
            highlightColor.withValues(alpha: 0.72),
            primaryColor.withValues(alpha: 0.10),
            Colors.transparent,
          ],
        ).createShader(Rect.fromCircle(center: lobe1, radius: radius * 0.62)),
    );

    final lobe2 = Offset(
      center.dx + math.cos(phase + 2.3) * radius * 0.32,
      center.dy + math.sin(phase * 0.9 + 1.4) * radius * 0.30,
    );
    canvas.drawCircle(
      lobe2,
      radius * 0.58,
      Paint()
        ..shader = RadialGradient(
          colors: [
            const Color(0xFFA78BFA).withValues(alpha: 0.52),
            secondaryColor.withValues(alpha: 0.12),
            Colors.transparent,
          ],
        ).createShader(Rect.fromCircle(center: lobe2, radius: radius * 0.58)),
    );

    // Lower internal caustic crescent reflection
    final causticCenter = Offset(
      center.dx + radius * 0.10,
      center.dy + radius * 0.52,
    );
    canvas.drawCircle(
      causticCenter,
      radius * 0.48,
      Paint()
        ..shader = RadialGradient(
          colors: [
            const Color(0xFF93C5FD).withValues(alpha: 0.42),
            Colors.transparent,
          ],
        ).createShader(Rect.fromCircle(center: causticCenter, radius: radius * 0.48)),
    );

    // Crisp glossy top-left glass specular highlight
    final specRect = Rect.fromCenter(
      center: Offset(center.dx - radius * 0.24, center.dy - radius * 0.34),
      width: radius * 0.85,
      height: radius * 0.44,
    );
    canvas.save();
    canvas.translate(specRect.center.dx, specRect.center.dy);
    canvas.rotate(-0.45);
    canvas.translate(-specRect.center.dx, -specRect.center.dy);
    canvas.drawOval(
      specRect,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            Colors.white.withValues(alpha: 0.62),
            Colors.white.withValues(alpha: 0.04),
          ],
        ).createShader(specRect),
    );
    canvas.restore();

    canvas.restore();

    // Subtle crisp glass rim stroke
    canvas.drawCircle(
      center,
      radius,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = orbSize > 60 ? 1.5 : 0.8
        ..shader = SweepGradient(
          transform: GradientRotation(phase * 0.35),
          colors: [
            highlightColor.withValues(alpha: 0.65),
            primaryColor.withValues(alpha: 0.18),
            Colors.white.withValues(alpha: 0.45),
            secondaryColor.withValues(alpha: 0.22),
            highlightColor.withValues(alpha: 0.65),
          ],
        ).createShader(orbRect),
    );
  }

  @override
  bool shouldRepaint(covariant _GlassOrbPainter old) {
    return old.phase != phase ||
        old.pulseLevel != pulseLevel ||
        old.primaryColor != primaryColor ||
        old.orbSize != orbSize ||
        old.showRings != showRings;
  }
}
