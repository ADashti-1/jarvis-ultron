import React, { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { OrbAppearance, UltronState } from '../types'

interface UltronOrbProps {
  state: UltronState
  audioLevel: number
  compact?: boolean
  paused?: boolean
  appearance?: OrbAppearance
}

const IDLE_THEMES: Record<OrbAppearance, { primary: number; secondary: number }> = {
  'ultron-cyan': { primary: 0x00e5ff, secondary: 0x0284c7 },
  'jarvis-gold': { primary: 0xf59e0b, secondary: 0xd97706 },
  'crimson-core': { primary: 0xff4d4f, secondary: 0xbe123c },
  'emerald-pulse': { primary: 0x10b981, secondary: 0x059669 },
}

const STATE_COLORS: Record<UltronState, { primary: number; secondary: number; speed: number }> = {
  idle: { primary: 0x00e5ff, secondary: 0x0284c7, speed: 0.45 },
  listening: { primary: 0x00ffa3, secondary: 0x00e5ff, speed: 1.15 },
  processing: { primary: 0xffb703, secondary: 0xf97316, speed: 1.7 },
  speaking: { primary: 0x38bdf8, secondary: 0xe0f2fe, speed: 1.25 },
  executing: { primary: 0xff4d4f, secondary: 0xf59e0b, speed: 2.1 },
  error: { primary: 0xef4444, secondary: 0x7f1d1d, speed: 0.35 },
}

export const UltronOrb: React.FC<UltronOrbProps> = ({
  state,
  audioLevel,
  compact = false,
  paused = false,
  appearance = 'ultron-cyan',
}) => {
  const mountRef = useRef<HTMLDivElement>(null)
  const stateRef = useRef<UltronState>(state)
  const audioRef = useRef<number>(audioLevel)
  const pausedRef = useRef<boolean>(paused)
  const appearanceRef = useRef<OrbAppearance>(appearance)

  useEffect(() => {
    stateRef.current = state
  }, [state])

  useEffect(() => {
    audioRef.current = audioLevel
  }, [audioLevel])

  useEffect(() => {
    pausedRef.current = paused
  }, [paused])

  useEffect(() => {
    appearanceRef.current = appearance
  }, [appearance])

  useEffect(() => {
    const container = mountRef.current
    if (!container) return

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(
      45,
      container.clientWidth / Math.max(1, container.clientHeight),
      0.1,
      100
    )
    camera.position.z = compact ? 5.2 : 6.2

    const renderer = new THREE.WebGLRenderer({
      antialias: !compact,
      alpha: true,
      powerPreference: 'low-power',
    })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, compact ? 1.5 : 2))
    renderer.setSize(Math.max(1, container.clientWidth), Math.max(1, container.clientHeight))
    container.appendChild(renderer.domElement)

    const rootGroup = new THREE.Group()
    scene.add(rootGroup)

    // 1. Inner neural wireframe core (Icosahedron)
    const coreGeo = new THREE.IcosahedronGeometry(1.25, compact ? 1 : 2)
    const coreMat = new THREE.MeshBasicMaterial({
      color: 0x00e5ff,
      wireframe: true,
      transparent: true,
      opacity: compact ? 0.72 : 0.55,
    })
    const coreMesh = new THREE.Mesh(coreGeo, coreMat)
    rootGroup.add(coreMesh)

    // 2. Inner plasma sphere
    const innerGeo = new THREE.SphereGeometry(0.78, compact ? 16 : 32, compact ? 16 : 32)
    const innerMat = new THREE.MeshBasicMaterial({
      color: 0x0284c7,
      transparent: true,
      opacity: compact ? 0.5 : 0.32,
    })
    const innerSphere = new THREE.Mesh(innerGeo, innerMat)
    rootGroup.add(innerSphere)

    // 3. Counter-rotating holographic HUD rings
    const ringSegments = compact ? 48 : 96
    const ringMat1 = new THREE.MeshBasicMaterial({
      color: 0x00e5ff,
      transparent: true,
      opacity: 0.55,
      side: THREE.DoubleSide,
    })
    const ring1 = new THREE.Mesh(new THREE.RingGeometry(1.75, 1.84, ringSegments), ringMat1)
    ring1.rotation.x = Math.PI * 0.38
    rootGroup.add(ring1)

    const ringMat2 = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.38,
      side: THREE.DoubleSide,
    })
    const ring2 = new THREE.Mesh(new THREE.RingGeometry(2.05, 2.11, ringSegments), ringMat2)
    ring2.rotation.y = Math.PI * 0.42
    rootGroup.add(ring2)

    const ringMat3 = new THREE.MeshBasicMaterial({
      color: 0x00e5ff,
      transparent: true,
      opacity: 0.24,
      wireframe: true,
    })
    const ring3 = new THREE.Mesh(new THREE.TorusGeometry(2.38, 0.018, 6, ringSegments), ringMat3)
    ring3.rotation.x = Math.PI * 0.18
    rootGroup.add(ring3)

    // 4. Orbiting holographic particle halo (reduced count in compact mode for battery efficiency)
    const particleCount = compact ? 90 : 420
    const positions = new Float32Array(particleCount * 3)
    for (let i = 0; i < particleCount; i++) {
      const r = 1.55 + Math.random() * 1.45
      const theta = Math.random() * Math.PI * 2
      const phi = Math.acos(2 * Math.random() - 1)
      positions[i * 3] = r * Math.sin(phi) * Math.cos(theta)
      positions[i * 3 + 1] = r * Math.sin(phi) * Math.sin(theta)
      positions[i * 3 + 2] = r * Math.cos(phi)
    }
    const particleGeo = new THREE.BufferGeometry()
    particleGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    const particleMat = new THREE.PointsMaterial({
      color: 0x00e5ff,
      size: compact ? 0.08 : 0.035,
      transparent: true,
      opacity: 0.78,
    })
    const particles = new THREE.Points(particleGeo, particleMat)
    rootGroup.add(particles)

    const targetPrimary = new THREE.Color(0x00e5ff)
    const targetSecondary = new THREE.Color(0x0284c7)
    let frameId = 0
    let lastRenderTs = 0
    let elapsed = 0

    const animate = (now: number) => {
      frameId = requestAnimationFrame(animate)

      // Suspend GPU rendering completely when hidden or document not visible (Galaxy Book5 Pro battery optimisation)
      if (pausedRef.current || document.hidden) {
        lastRenderTs = now
        return
      }

      // Throttle FPS when idle (24fps in compact pill idle, 30fps in full idle, 60fps when active)
      const isIdle = stateRef.current === 'idle'
      const minFrameMs = isIdle ? (compact ? 42 : 33) : 16
      if (lastRenderTs && now - lastRenderTs < minFrameMs) {
        return
      }
      const dt = lastRenderTs ? Math.min((now - lastRenderTs) / 1000, 0.06) : 0.016
      lastRenderTs = now
      elapsed += dt

      const baseCfg = STATE_COLORS[stateRef.current] || STATE_COLORS.idle
      const idleTheme = IDLE_THEMES[appearanceRef.current] || IDLE_THEMES['ultron-cyan']
      const primaryHex = isIdle ? idleTheme.primary : baseCfg.primary
      const secondaryHex = isIdle ? idleTheme.secondary : baseCfg.secondary
      const lvl = audioRef.current

      targetPrimary.setHex(primaryHex)
      targetSecondary.setHex(secondaryHex)

      coreMat.color.lerp(targetPrimary, 0.1)
      ringMat1.color.lerp(targetPrimary, 0.1)
      ringMat2.color.lerp(targetSecondary, 0.1)
      ringMat3.color.lerp(targetPrimary, 0.1)
      innerMat.color.lerp(targetSecondary, 0.1)
      particleMat.color.lerp(targetPrimary, 0.1)

      const spd = baseCfg.speed
      coreMesh.rotation.y += dt * 0.45 * spd
      coreMesh.rotation.x += dt * 0.22 * spd
      ring1.rotation.z += dt * 0.65 * spd
      ring2.rotation.z -= dt * 0.48 * spd
      ring2.rotation.x += dt * 0.15 * spd
      ring3.rotation.y -= dt * 0.35 * spd
      particles.rotation.y += dt * 0.18 * spd
      particles.rotation.z += dt * 0.08 * spd

      const syntheticPulse =
        stateRef.current === 'speaking' || stateRef.current === 'listening'
          ? 0.07 * Math.sin(elapsed * 11.0)
          : 0.03 * Math.sin(elapsed * 2.2)
      const scale = 1.0 + syntheticPulse + lvl * 0.24
      coreMesh.scale.setScalar(scale)
      innerSphere.scale.setScalar(0.95 + lvl * 0.32 + Math.sin(elapsed * 4) * 0.04)

      renderer.render(scene, camera)
    }

    frameId = requestAnimationFrame(animate)

    const onResize = () => {
      if (!container) return
      const w = Math.max(1, container.clientWidth)
      const h = Math.max(1, container.clientHeight)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      renderer.setSize(w, h)
    }
    const resizeObserver = new ResizeObserver(onResize)
    resizeObserver.observe(container)

    return () => {
      cancelAnimationFrame(frameId)
      resizeObserver.disconnect()
      renderer.dispose()
      coreGeo.dispose()
      coreMat.dispose()
      innerGeo.dispose()
      innerMat.dispose()
      ring1.geometry.dispose()
      ringMat1.dispose()
      ring2.geometry.dispose()
      ringMat2.dispose()
      ring3.geometry.dispose()
      ringMat3.dispose()
      particleGeo.dispose()
      particleMat.dispose()
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement)
      }
    }
  }, [compact])

  return <div ref={mountRef} style={{ width: '100%', height: '100%' }} />
}
