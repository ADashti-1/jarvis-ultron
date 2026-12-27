import React, { useEffect, useState } from 'react'
import { Cpu, Zap, RefreshCw, Activity, CheckCircle2, AlertTriangle } from 'lucide-react'
import { apiGet, apiPost } from '../api'

export const HardwarePanel: React.FC = () => {
  const [diag, setDiag] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [bench, setBench] = useState<any>(null)
  const [benchDevice, setBenchDevice] = useState('NPU')
  const [runningBench, setRunningBench] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')

  const load = async (refresh = false) => {
    setLoading(true)
    try {
      const data = await apiGet(`/api/hardware?refresh=${refresh}`)
      setDiag(data)
    } catch (e: any) {
      setStatusMsg(e.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load(false)
  }, [])

  const selectDevice = async (device: string) => {
    try {
      await apiPost('/api/hardware/device', { device })
      setStatusMsg(`Preferred OpenVINO inference device set to ${device}`)
      await load(false)
    } catch (e: any) {
      setStatusMsg(e.message)
    }
  }

  const runBenchmark = async () => {
    setRunningBench(true)
    setStatusMsg('')
    try {
      const res = await apiPost('/api/hardware/benchmark', { device: benchDevice })
      setBench(res)
      await load(false)
    } catch (e: any) {
      setStatusMsg(e.message)
    } finally {
      setRunningBench(false)
    }
  }

  const ov = diag?.openvino
  const inv = diag?.inventory
  const tel = diag?.telemetry

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span className="hud-title">Intel NPU & OpenVINO Hardware Diagnostics</span>
        <button className="hud-btn" onClick={() => load(true)} disabled={loading}>
          <RefreshCw size={13} /> Refresh
        </button>
      </div>

      {statusMsg && (
        <div className="mono" style={{ fontSize: 11, color: '#00e5ff' }}>
          {statusMsg}
        </div>
      )}

      {/* NPU / GPU / CPU Summary Cards */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
        <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
            <Zap size={15} color={ov?.npu_available ? '#10b981' : '#ffb703'} />
            <span className="hud-title">Intel NPU</span>
          </div>
          <div style={{ fontSize: 13, fontWeight: 700, color: ov?.npu_available ? '#10b981' : '#ffb703' }}>
            {ov?.npu_available ? 'DETECTED (OpenVINO)' : 'NOT DETECTED'}
            {tel?.npu?.percent !== null && tel?.npu?.percent !== undefined ? ` · ${tel.npu.percent}%` : ''}
          </div>
          <div style={{ fontSize: 11, color: '#7aa2bd', marginTop: 4 }}>
            {ov?.devices?.find((d: any) => d.device_type === 'NPU')?.full_name || 'No OpenVINO NPU plugin active'}
          </div>
          {tel?.npu?.note && (
            <div style={{ fontSize: 10, color: '#64748b', marginTop: 3 }}>
              {tel.npu.note}
            </div>
          )}
        </div>

        <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
            <Activity size={15} color={ov?.gpu_available ? '#00e5ff' : '#7aa2bd'} />
            <span className="hud-title">Intel GPU</span>
          </div>
          <div style={{ fontSize: 13, fontWeight: 700 }}>
            {ov?.gpu_available ? 'AVAILABLE' : 'UNAVAILABLE'}
            {tel?.gpu?.percent !== null && tel?.gpu?.percent !== undefined ? ` · ${tel.gpu.percent}%` : ''}
          </div>
          <div style={{ fontSize: 11, color: '#7aa2bd', marginTop: 4 }}>
            {ov?.devices?.find((d: any) => d.device_type === 'GPU')?.full_name || inv?.gpus?.[0]?.name || '—'}
          </div>
        </div>

        <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
            <Cpu size={15} color="#38bdf8" />
            <span className="hud-title">CPU & RAM</span>
          </div>
          <div style={{ fontSize: 13, fontWeight: 700 }}>
            {tel ? `${tel.cpu.percent}% CPU · ${tel.ram.used_gb}/${tel.ram.total_gb} GB` : '—'}
          </div>
          <div style={{ fontSize: 11, color: '#7aa2bd', marginTop: 4 }}>
            {inv?.cpu_name || 'Detecting...'}
          </div>
        </div>
      </div>

      {/* Preferred Device Selector */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          Preferred OpenVINO Inference Device (Active: {ov?.preferred_device || 'AUTO'})
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {['AUTO', 'NPU', 'GPU', 'CPU'].map((dev) => (
            <button
              key={dev}
              className="hud-btn"
              style={{
                borderColor: ov?.preferred_device === dev ? '#00ffa3' : undefined,
                background: ov?.preferred_device === dev ? 'rgba(0, 255, 163, 0.16)' : undefined,
              }}
              onClick={() => selectDevice(dev)}
            >
              {dev}
            </button>
          ))}
        </div>
        <div style={{ fontSize: 11, color: '#7aa2bd', marginTop: 8 }}>
          OpenVINO {ov?.openvino_version || 'Not Installed'} · OpenVINO GenAI{' '}
          <strong style={{ color: ov?.openvino_genai_installed ? '#10b981' : '#ffb703' }}>
            {ov?.openvino_genai_installed ? 'Installed' : 'Not Installed'}
          </strong>{' '}
          · ONNX Runtime {ov?.onnxruntime_version || 'Not Installed'} · Last actual execution device:{' '}
          <strong style={{ color: '#e0f7ff' }}>{ov?.last_inference_device || 'CPU'}</strong>
        </div>
        <div style={{ fontSize: 10.5, color: '#64748b', marginTop: 4 }} className="mono">
          NPU IR Models: {(ov?.local_npu_models || []).length} ({ov?.local_npu_models_dir || 'models/openvino'}) · Cache: {ov?.cache_dir || 'data/openvino_cache'}
        </div>
        {ov?.last_npu_error && (
          <div style={{ fontSize: 11, color: '#fca5a5', marginTop: 4 }} className="mono">
            Last NPU notice: {ov.last_npu_error}
          </div>
        )}
      </div>

      {/* Live Honest OpenVINO Benchmark */}
      <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
        <div className="hud-title" style={{ marginBottom: 8 }}>
          Live Inference Verification & Latency Probe
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10 }}>
          <select
            className="hud-input"
            style={{ width: 130 }}
            value={benchDevice}
            onChange={(e) => setBenchDevice(e.target.value)}
          >
            <option value="NPU">Target: NPU</option>
            <option value="GPU">Target: GPU</option>
            <option value="CPU">Target: CPU</option>
            <option value="AUTO">Target: AUTO</option>
          </select>
          <button className="hud-btn" onClick={runBenchmark} disabled={runningBench}>
            <Zap size={13} /> {runningBench ? 'Compiling & Benchmarking...' : 'Run Real OpenVINO Probe'}
          </button>
        </div>

        {bench && (
          <div
            className="mono"
            style={{
              fontSize: 12,
              background: 'rgba(0,0,0,0.35)',
              padding: 10,
              borderRadius: 6,
              border: '1px solid rgba(0,229,255,0.2)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
              {bench.supported ? (
                <CheckCircle2 size={14} color="#10b981" />
              ) : (
                <AlertTriangle size={14} color="#ffb703" />
              )}
              <span>
                Requested: <strong>{bench.requested_device}</strong> → Actual Execution Device:{' '}
                <strong style={{ color: '#00ffa3' }}>{bench.actual_device}</strong>
              </span>
            </div>
            <div>
              Compile: {bench.compile_ms ?? '—'} ms · Avg Inference Latency:{' '}
              <strong>{bench.latency_ms ?? '—'} ms</strong> · Fallback Used:{' '}
              {String(bench.fallback_used)}
            </div>
          </div>
        )}
      </div>

      {/* Detected OpenVINO Devices Table */}
      {ov?.devices?.length > 0 && (
        <div className="hud-panel" style={{ padding: 12, borderRadius: 8 }}>
          <div className="hud-title" style={{ marginBottom: 8 }}>
            Detected OpenVINO Compute Devices
          </div>
          {ov.devices.map((d: any) => (
            <div
              key={d.id}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                padding: '6px 0',
                borderBottom: '1px solid rgba(255,255,255,0.06)',
                fontSize: 12,
              }}
            >
              <span className="mono" style={{ color: '#00e5ff', fontWeight: 700 }}>
                {d.id}
              </span>
              <span>{d.full_name}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
