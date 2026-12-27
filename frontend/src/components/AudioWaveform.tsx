import React, { useEffect, useRef } from 'react'
import { UltronState } from '../types'

interface AudioWaveformProps {
  state: UltronState
  audioLevel: number
}

export const AudioWaveform: React.FC<AudioWaveformProps> = ({ state, audioLevel }) => {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const stateRef = useRef(state)
  const levelRef = useRef(audioLevel)

  useEffect(() => {
    stateRef.current = state
  }, [state])

  useEffect(() => {
    levelRef.current = audioLevel
  }, [audioLevel])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    let animId = 0
    let phase = 0
    const bars = 44

    const draw = () => {
      animId = requestAnimationFrame(draw)
      phase += 0.08
      const w = canvas.width
      const h = canvas.height
      ctx.clearRect(0, 0, w, h)

      const st = stateRef.current
      const color =
        st === 'executing'
          ? '#ff4d4f'
          : st === 'processing'
          ? '#ffb703'
          : st === 'listening'
          ? '#00ffa3'
          : st === 'error'
          ? '#ef4444'
          : '#00e5ff'

      const baseAmp =
        st === 'speaking'
          ? 0.55
          : st === 'listening'
          ? Math.max(0.28, levelRef.current)
          : st === 'processing' || st === 'executing'
          ? 0.38
          : 0.12

      const barW = w / bars
      ctx.fillStyle = color

      for (let i = 0; i < bars; i++) {
        const distFromCenter = Math.abs(i - bars / 2) / (bars / 2)
        const envelope = 1.0 - distFromCenter * 0.72
        const wave =
          Math.abs(Math.sin(phase + i * 0.35) * Math.cos(phase * 0.6 + i * 0.17))
        const amp = Math.max(0.08, (baseAmp + levelRef.current * 0.7) * envelope * (0.35 + wave * 0.85))
        const barH = Math.min(h - 4, amp * h)
        const x = i * barW + 1.5
        const y = (h - barH) / 2
        ctx.globalAlpha = 0.45 + envelope * 0.55
        ctx.fillRect(x, y, Math.max(2, barW - 3), barH)
      }
      ctx.globalAlpha = 1
    }

    draw()
    return () => cancelAnimationFrame(animId)
  }, [])

  return (
    <canvas
      ref={canvasRef}
      width={340}
      height={46}
      style={{ width: '100%', maxWidth: 340, height: 46, display: 'block' }}
    />
  )
}
