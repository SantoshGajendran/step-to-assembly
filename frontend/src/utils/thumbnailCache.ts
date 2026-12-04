import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';

const DB_NAME = 'step_to_assembly_thumbs_v1';
const STORE_NAME = 'thumbs';
const memoryCache = new Map<string, string>();
const gltfLoader = new GLTFLoader();

let rendererSingleton: THREE.WebGLRenderer | null = null;
let dbPromise: Promise<IDBDatabase | null> | null = null;

function openThumbDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null);
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME);
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  return dbPromise;
}

async function readIdbThumb(key: string): Promise<string | null> {
  const db = await openThumbDb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const req = tx.objectStore(STORE_NAME).get(key);
      req.onsuccess = () => resolve((req.result as string) || null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function writeIdbThumb(key: string, dataUrl: string): Promise<void> {
  const db = await openThumbDb();
  if (!db) return;
  try {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    tx.objectStore(STORE_NAME).put(dataUrl, key);
  } catch {
    // Ignore storage quota errors
  }
}

function getOffscreenRenderer(): THREE.WebGLRenderer | null {
  if (typeof document === 'undefined') return null;
  if (rendererSingleton) return rendererSingleton;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 128;
    canvas.height = 128;
    const r = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      preserveDrawingBuffer: true,
    });
    r.setSize(128, 128, false);
    r.setClearColor(0xf8fafc, 1);
    rendererSingleton = r;
    return r;
  } catch {
    return null;
  }
}

async function renderMeshThumbnail(url: string): Promise<string | null> {
  const renderer = getOffscreenRenderer();
  if (!renderer) return null;

  return new Promise((resolve) => {
    gltfLoader.load(
      url,
      (gltf) => {
        try {
          const scene = new THREE.Scene();
          const root = gltf.scene.clone(true);
          const mat = new THREE.MeshStandardMaterial({
            color: '#2B5B84',
            roughness: 0.48,
            metalness: 0.15,
          });
          const edgeMat = new THREE.LineBasicMaterial({ color: '#0B2A4A', opacity: 0.65, transparent: true });

          let totalTris = 0;
          root.traverse((obj) => {
            if ((obj as THREE.Mesh).isMesh) {
              const m = obj as THREE.Mesh;
              m.material = mat;
              const geo = m.geometry;
              const tri = geo.index ? geo.index.count / 3 : (geo.attributes.position?.count ?? 0) / 3;
              totalTris += tri;
            }
          });

          if (totalTris <= 25000) {
            root.traverse((obj) => {
              if ((obj as THREE.Mesh).isMesh) {
                const m = obj as THREE.Mesh;
                const edges = new THREE.EdgesGeometry(m.geometry, 28);
                const lines = new THREE.LineSegments(edges, edgeMat);
                m.add(lines);
              }
            });
          }

          scene.add(root);
          scene.add(new THREE.AmbientLight(0xffffff, 0.72));
          const dir1 = new THREE.DirectionalLight(0xffffff, 0.9);
          dir1.position.set(1.2, 1.8, 1.4);
          scene.add(dir1);
          const dir2 = new THREE.DirectionalLight(0xffffff, 0.35);
          dir2.position.set(-1.0, -0.8, -1.0);
          scene.add(dir2);

          const box = new THREE.Box3().setFromObject(root);
          const center = box.getCenter(new THREE.Vector3());
          const size = box.getSize(new THREE.Vector3());
          const maxDim = Math.max(1, size.x, size.y, size.z);

          const camera = new THREE.PerspectiveCamera(34, 1, 0.1, maxDim * 20);
          const dist = maxDim * 1.85;
          camera.position.set(center.x + dist * 0.78, center.y + dist * 0.62, center.z + dist * 0.78);
          camera.lookAt(center);
          camera.updateProjectionMatrix();

          renderer.render(scene, camera);
          const dataUrl = renderer.domElement.toDataURL('image/png');

          mat.dispose();
          edgeMat.dispose();
          root.traverse((obj) => {
            if ((obj as THREE.Mesh).isMesh || (obj as THREE.LineSegments).isLineSegments) {
              (obj as THREE.Mesh).geometry?.dispose();
            }
          });
          resolve(dataUrl);
        } catch {
          resolve(null);
        }
      },
      undefined,
      () => resolve(null)
    );
  });
}

export function getCachedThumbnail(fileHash: string, meshId: string): string | null {
  return memoryCache.get(`${fileHash}:${meshId}`) ?? null;
}

export function startBackgroundThumbnails(
  fileHash: string,
  meshIds: string[],
  glbFiles: Record<string, string>,
  onUpdate: (thumbs: Record<string, string>, done: number, total: number) => void
): () => void {
  let cancelled = false;
  const uniqueIds = Array.from(new Set(meshIds.filter((id) => !!id && !!glbFiles[id])));
  const total = uniqueIds.length;
  if (total === 0) {
    onUpdate({}, 0, 0);
    return () => {};
  }

  const out: Record<string, string> = {};
  let done = 0;

  const run = async () => {
    for (let i = 0; i < uniqueIds.length; i++) {
      if (cancelled) return;
      const mid = uniqueIds[i];
      const key = `${fileHash}:${mid}`;

      let url = memoryCache.get(key) ?? null;
      if (!url) {
        url = await readIdbThumb(key);
        if (url) memoryCache.set(key, url);
      }
      if (!url && !cancelled) {
        const glbUrl = glbFiles[mid];
        url = await renderMeshThumbnail(glbUrl);
        if (url) {
          memoryCache.set(key, url);
          writeIdbThumb(key, url);
        }
      }

      done += 1;
      if (url) out[mid] = url;
      if (!cancelled && (done % 3 === 0 || done === total)) {
        onUpdate({ ...out }, done, total);
      }
      // Yield to main thread so UI never blocks
      await new Promise((r) => setTimeout(r, 12));
    }
  };

  run();
  return () => {
    cancelled = true;
  };
}
