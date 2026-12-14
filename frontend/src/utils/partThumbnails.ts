import * as THREE from 'three';

export interface ThumbnailAsset {
  geometry: THREE.BufferGeometry;
  edges: THREE.EdgesGeometry;
}

const THUMB_SIZE = 72;
const ISO_DIR = new THREE.Vector3(1, 0.82, 1).normalize();

/**
 * Renders miniature isometric 3D icons for each unique mesh asset using a
 * single temporary offscreen WebGLRenderer that is disposed before returning.
 */
export function renderMeshThumbnails(
  assets: Map<string, ThumbnailAsset>
): Record<string, string> {
  const thumbnails: Record<string, string> = {};
  if (assets.size === 0 || typeof document === 'undefined') return thumbnails;

  let renderer: THREE.WebGLRenderer | null = null;
  let fillMaterial: THREE.MeshStandardMaterial | null = null;
  let edgeMaterial: THREE.LineBasicMaterial | null = null;

  try {
    renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      preserveDrawingBuffer: true,
    });
    renderer.setSize(THUMB_SIZE, THUMB_SIZE, false);
    renderer.setPixelRatio(1);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 0.82));
    const keyLight = new THREE.DirectionalLight(0xffffff, 0.95);
    keyLight.position.set(1.5, 2.2, 1.4);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0xe2e8f0, 0.45);
    fillLight.position.set(-1.5, -1.0, -1.2);
    scene.add(fillLight);

    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 100000);
    fillMaterial = new THREE.MeshStandardMaterial({
      color: '#8FA9D0',
      roughness: 0.45,
      metalness: 0.12,
    });
    edgeMaterial = new THREE.LineBasicMaterial({ color: '#0B2A4A' });

    const box = new THREE.Box3();
    const center = new THREE.Vector3();
    const size = new THREE.Vector3();
    const corner = new THREE.Vector3();
    const camCorner = new THREE.Vector3();

    for (const [meshId, asset] of assets.entries()) {
      if (!asset.geometry.boundingBox) {
        asset.geometry.computeBoundingBox();
      }
      if (!asset.geometry.boundingBox) continue;

      box.copy(asset.geometry.boundingBox);
      if (box.isEmpty()) continue;

      box.getCenter(center);
      box.getSize(size);
      const diag = Math.max(size.length(), 1e-3);

      const group = new THREE.Group();
      const mesh = new THREE.Mesh(asset.geometry, fillMaterial);
      const edges = new THREE.LineSegments(asset.edges, edgeMaterial);
      mesh.position.set(-center.x, -center.y, -center.z);
      edges.position.set(-center.x, -center.y, -center.z);
      group.add(mesh);
      group.add(edges);
      scene.add(group);

      camera.position.copy(ISO_DIR).multiplyScalar(diag * 2.5);
      camera.up.set(0, 1, 0);
      camera.lookAt(0, 0, 0);
      camera.updateMatrixWorld();

      let maxX = 0;
      let maxY = 0;
      for (let ix = 0; ix < 2; ix++) {
        for (let iy = 0; iy < 2; iy++) {
          for (let iz = 0; iz < 2; iz++) {
            corner.set(
              (ix === 0 ? box.min.x : box.max.x) - center.x,
              (iy === 0 ? box.min.y : box.max.y) - center.y,
              (iz === 0 ? box.min.z : box.max.z) - center.z
            );
            camCorner.copy(corner).applyMatrix4(camera.matrixWorldInverse);
            maxX = Math.max(maxX, Math.abs(camCorner.x));
            maxY = Math.max(maxY, Math.abs(camCorner.y));
          }
        }
      }

      const halfExtent = Math.max(maxX, maxY, 1e-4) * 1.18;
      camera.left = -halfExtent;
      camera.right = halfExtent;
      camera.top = halfExtent;
      camera.bottom = -halfExtent;
      camera.near = 0.01;
      camera.far = diag * 8;
      camera.updateProjectionMatrix();

      renderer.render(scene, camera);
      thumbnails[meshId] = renderer.domElement.toDataURL('image/png');
      scene.remove(group);
    }
  } catch {
    return thumbnails;
  } finally {
    fillMaterial?.dispose();
    edgeMaterial?.dispose();
    if (renderer) {
      renderer.dispose();
      renderer.forceContextLoss();
    }
  }

  return thumbnails;
}
