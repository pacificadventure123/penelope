import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import { Box, Eye, Grid, RotateCcw, RefreshCw } from 'lucide-react'

interface CadViewport3DProps {
  stlUrl: string | null
  reloadKey: string | number
}

export function CadViewport3D({ stlUrl, reloadKey }: CadViewport3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [wireframe, setWireframe] = useState(false)
  const [shading, setShading] = useState<'metal' | 'clay' | 'xray'>('metal')
  const [autoRotate, setAutoRotate] = useState(true)
  const [loading, setLoading] = useState(false)
  const [loadErr, setLoadErr] = useState<string | null>(null)

  const meshRef = useRef<THREE.Mesh | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const defaultCamPosRef = useRef<THREE.Vector3>(new THREE.Vector3(120, 95, 130))
  const defaultTargetRef = useRef<THREE.Vector3>(new THREE.Vector3(0, 20, 0))

  // Update material properties live without reloading STL
  useEffect(() => {
    const mesh = meshRef.current
    if (!mesh) return
    const mat = mesh.material as THREE.MeshStandardMaterial
    if (!mat) return
    mat.wireframe = wireframe
    if (shading === 'metal') {
      mat.color.set('#38bdf8')
      mat.metalness = 0.42
      mat.roughness = 0.32
      mat.transparent = false
      mat.opacity = 1.0
    } else if (shading === 'clay') {
      mat.color.set('#cbd5e1')
      mat.metalness = 0.05
      mat.roughness = 0.78
      mat.transparent = false
      mat.opacity = 1.0
    } else {
      mat.color.set('#22d3ee')
      mat.metalness = 0.2
      mat.roughness = 0.2
      mat.transparent = true
      mat.opacity = 0.45
    }
    mat.needsUpdate = true
  }, [wireframe, shading])

  useEffect(() => {
    if (controlsRef.current) {
      controlsRef.current.autoRotate = autoRotate
    }
  }, [autoRotate])

  useEffect(() => {
    const el = containerRef.current
    if (!el || !stlUrl) return

    let disposed = false
    setLoading(true)
    setLoadErr(null)

    const width = el.clientWidth || 720
    const height = el.clientHeight || 440

    const scene = new THREE.Scene()
    scene.background = new THREE.Color('#080d18')

    const camera = new THREE.PerspectiveCamera(42, width / height, 0.5, 4000)
    camera.position.set(140, 100, 140)
    cameraRef.current = camera

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false })
    renderer.setSize(width, height)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    el.innerHTML = ''
    el.appendChild(renderer.domElement)

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.autoRotate = autoRotate
    controls.autoRotateSpeed = 1.4
    controlsRef.current = controls

    // Studio CAD 3-point lighting
    const hemi = new THREE.HemisphereLight('#e0f2fe', '#0f172a', 1.1)
    scene.add(hemi)
    const dir1 = new THREE.DirectionalLight('#ffffff', 1.35)
    dir1.position.set(160, 220, 180)
    scene.add(dir1)
    const dir2 = new THREE.DirectionalLight('#60a5fa', 0.65)
    dir2.position.set(-140, 90, -120)
    scene.add(dir2)

    // Millimeter build plate grid & axis helper
    const grid = new THREE.GridHelper(260, 26, '#38bdf8', '#1e293b')
    scene.add(grid)
    const axes = new THREE.AxesHelper(45)
    scene.add(axes)

    const loader = new STLLoader()
    loader.load(
      `${stlUrl}?t=${reloadKey}`,
      (geometry) => {
        if (disposed) return
        // Penelope CAD uses Z-up; Three.js uses Y-up -> rotate -90 deg around X
        geometry.rotateX(-Math.PI / 2)
        geometry.computeVertexNormals()
        geometry.computeBoundingBox()

        const bb = geometry.boundingBox!
        const center = new THREE.Vector3()
        const size = new THREE.Vector3()
        bb.getCenter(center)
        bb.getSize(size)
        geometry.translate(-center.x, -bb.min.y, -center.z)

        const mat = new THREE.MeshStandardMaterial({
          color: shading === 'clay' ? '#cbd5e1' : shading === 'xray' ? '#22d3ee' : '#38bdf8',
          metalness: shading === 'metal' ? 0.42 : 0.1,
          roughness: shading === 'clay' ? 0.78 : 0.32,
          wireframe,
          transparent: shading === 'xray',
          opacity: shading === 'xray' ? 0.45 : 1.0,
        })

        const mesh = new THREE.Mesh(geometry, mat)
        scene.add(mesh)
        meshRef.current = mesh

        // Auto-frame camera nicely around bounding sphere
        const maxDim = Math.max(size.x, size.y, size.z, 25)
        const dist = maxDim * 1.95
        const target = new THREE.Vector3(0, size.y * 0.45, 0)
        const pos = new THREE.Vector3(dist * 0.85, dist * 0.65, dist * 0.9)
        camera.position.copy(pos)
        controls.target.copy(target)
        controls.update()
        defaultCamPosRef.current.copy(pos)
        defaultTargetRef.current.copy(target)
        setLoading(false)
      },
      undefined,
      () => {
        if (disposed) return
        setLoadErr('Could not load 3D STL geometry.')
        setLoading(false)
      },
    )

    let rafId = 0
    const animate = () => {
      if (disposed) return
      rafId = window.requestAnimationFrame(animate)
      controls.update()
      renderer.render(scene, camera)
    }
    animate()

    const onResize = () => {
      if (!el || disposed) return
      const nw = el.clientWidth || 720
      const nh = el.clientHeight || 440
      camera.aspect = nw / nh
      camera.updateProjectionMatrix()
      renderer.setSize(nw, nh)
    }
    window.addEventListener('resize', onResize)

    return () => {
      disposed = true
      window.cancelAnimationFrame(rafId)
      window.removeEventListener('resize', onResize)
      controls.dispose()
      renderer.dispose()
      meshRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stlUrl, reloadKey])

  const resetCamera = () => {
    if (!cameraRef.current || !controlsRef.current) return
    cameraRef.current.position.copy(defaultCamPosRef.current)
    controlsRef.current.target.copy(defaultTargetRef.current)
    controlsRef.current.update()
  }

  return (
    <div className="relative flex h-[430px] w-full flex-col overflow-hidden rounded-xl border border-white/10 bg-[#080d18]">
      {/* Viewport Controls Overlay */}
      <div className="absolute left-3 top-3 z-10 flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/90 p-1 text-[10.5px] backdrop-blur">
        {(['metal', 'clay', 'xray'] as const).map((m) => (
          <button
            key={m}
            onClick={() => setShading(m)}
            className={`rounded-md px-2 py-0.5 font-semibold capitalize transition ${
              shading === m ? 'bg-sky-500 text-slate-950' : 'text-slate-300 hover:bg-white/10'
            }`}
          >
            {m === 'xray' ? 'X-Ray' : m}
          </button>
        ))}
        <span className="h-3.5 w-px bg-white/15" />
        <button
          onClick={() => setWireframe((w) => !w)}
          className={`flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
            wireframe ? 'bg-indigo-500 text-white' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Grid className="h-3 w-3" />
          Wireframe
        </button>
        <button
          onClick={() => setAutoRotate((r) => !r)}
          className={`flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
            autoRotate ? 'bg-emerald-500/25 text-emerald-200' : 'text-slate-400 hover:bg-white/10'
          }`}
        >
          <RefreshCw className="h-3 w-3" />
          Spin
        </button>
        <button
          onClick={resetCamera}
          title="Reset camera angle"
          className="flex items-center gap-1 rounded-md px-2 py-0.5 text-slate-300 hover:bg-white/10"
        >
          <RotateCcw className="h-3 w-3" />
          Reset
        </button>
      </div>

      <div className="absolute bottom-2.5 right-3 z-10 rounded-md bg-[#0d1324]/80 px-2 py-0.5 font-mono text-[10px] text-slate-400">
        Drag to orbit · Right-drag to pan · Scroll to zoom
      </div>

      {loading && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-[#080d18]/70 text-xs text-sky-300">
          <Box className="mr-2 h-4 w-4 animate-spin" />
          Rendering 3D CAD geometry...
        </div>
      )}

      {loadErr && (
        <div className="flex h-full items-center justify-center text-xs text-rose-300">
          <Eye className="mr-1.5 h-4 w-4" />
          {loadErr}
        </div>
      )}

      <div ref={containerRef} className="h-full w-full cursor-grab active:cursor-grabbing" />
    </div>
  )
}
