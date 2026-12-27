import { useEffect, useMemo, useRef, useState } from "react";
import { AudioLines, File, FileText, Film, Folder, Globe, Image, LoaderCircle, X, type LucideIcon } from "lucide-react";
import { buildMaterialShelfView } from "./materialSummary";
import type { MaterialKind, MaterialContextSnapshot, MaterialShelfItemView } from "./materialTypes";

export type MaterialShelfProps = {
  pool: MaterialContextSnapshot | null;
  removeMaterialItem(materialId: string): Promise<void>;
  getMaterialThumbnail?(path: string): Promise<string | null>;
  onMaterialRemoved?(): void;
};

/**
 * MaterialShelf 渲染当前待提交 turn 的材料栏。
 *
 * @param props.pool 后端当前材料上下文快照。
 * @returns 有材料时返回资料栏；无材料时不占界面空间。
 */
export function MaterialShelf({ pool, removeMaterialItem, getMaterialThumbnail, onMaterialRemoved }: MaterialShelfProps) {
  const [thumbnailCache, setThumbnailCache] = useState<Record<string, string | null>>({});
  const [deletingMaterialIds, setDeletingMaterialIds] = useState<Set<string>>(() => new Set());
  const deletingMaterialIdsRef = useRef<Set<string>>(new Set());
  const poolWithThumbnails = useMemo(() => {
    if (!pool) {
      return null;
    }

    const stagedMaterials = pool.turn_material_context.staged_materials ?? [];
    return {
      ...pool,
      turn_material_context: {
        ...pool.turn_material_context,
        staged_materials: stagedMaterials.map(item => {
          const cacheKey = buildThumbnailCacheKey(item.material_id, item.path);
          const existingThumbnailDataUrl = (item as { thumbnailDataUrl?: string | null }).thumbnailDataUrl ?? null;
          return {
            ...item,
            thumbnailDataUrl: thumbnailCache[cacheKey] ?? existingThumbnailDataUrl
          };
        })
      }
    };
  }, [pool, thumbnailCache]);
  const view = buildMaterialShelfView(poolWithThumbnails);

  useEffect(() => {
    if (!getMaterialThumbnail || !pool) {
      return;
    }

    let disposed = false;
    for (const item of pool.turn_material_context.staged_materials ?? []) {
      if (!item.path) {
        continue;
      }

      const cacheKey = buildThumbnailCacheKey(item.material_id, item.path);
      if (cacheKey in thumbnailCache) {
        continue;
      }

      void getMaterialThumbnail(item.path).then(thumbnailDataUrl => {
        if (disposed) {
          return;
        }

        setThumbnailCache(current => ({
          ...current,
          [cacheKey]: thumbnailDataUrl
        }));
      }).catch(() => {
        if (disposed) {
          return;
        }

        setThumbnailCache(current => ({
          ...current,
          [cacheKey]: null
        }));
      });
    }

    return () => {
      disposed = true;
    };
  }, [getMaterialThumbnail, pool, thumbnailCache]);

  if (!view.isVisible) {
    return null;
  }

  return (
    <section className="material-shelf" aria-label="本轮材料">
      <div className="material-shelf-header">
        <strong>{view.title}</strong>
        <span>{view.countText}</span>
      </div>
      <ul className="material-shelf-strip">
        {view.items.map(item => (
          <li className="material-shelf-thumb" key={item.materialId}>
            <MaterialThumbnail item={item} />
            <span title={materialItemTitle(item)}>
              {item.displayName}
            </span>
            <button
              type="button"
              aria-label={`删除 ${item.displayName}`}
              title={deletingMaterialIds.has(item.materialId) ? "正在删除…" : `删除 ${item.fullDisplayName}`}
              disabled={deletingMaterialIds.has(item.materialId)}
              onClick={async () => {
                if (deletingMaterialIdsRef.current.has(item.materialId)) {
                  return;
                }
                deletingMaterialIdsRef.current.add(item.materialId);
                setDeletingMaterialIds(current => new Set(current).add(item.materialId));
                try {
                  await removeMaterialItem(item.materialId);
                  onMaterialRemoved?.();
                } catch {
                  // runtime 负责记录诊断和展示统一错误，材料栏只恢复可重试状态。
                } finally {
                  deletingMaterialIdsRef.current.delete(item.materialId);
                  setDeletingMaterialIds(current => {
                    const next = new Set(current);
                    next.delete(item.materialId);
                    return next;
                  });
                }
              }}
            >
              {deletingMaterialIds.has(item.materialId)
                ? <LoaderCircle className="chat-spin" size={14} aria-hidden="true" />
                : <X size={14} aria-hidden="true" />}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function MaterialThumbnail({ item }: { item: MaterialShelfItemView }) {
  if (item.thumbnailDataUrl) {
    return <img src={item.thumbnailDataUrl} alt="" draggable={false} />;
  }

  const [Icon, label] = item.mediaClass === "audio" ? [AudioLines, "音频"] as const
    : item.mediaClass === "video" ? [Film, "视频"] as const
      : materialIcons[item.kind];
  return (
    <div className="material-shelf-fallback" role="img" aria-label={label}>
      <Icon size={17} strokeWidth={1.7} aria-hidden="true" />
    </div>
  );
}

const materialIcons: Record<MaterialKind, [LucideIcon, string]> = {
  dragged_file: [File, "文件"],
  dragged_folder: [Folder, "文件夹"],
  clipboard_text: [FileText, "文本"],
  selected_text: [FileText, "文本"],
  selected_web: [Globe, "网页"],
  clipboard_image: [Image, "图片"],
  selected_image: [Image, "图片"]
};

function buildThumbnailCacheKey(materialId: string, path: string | null): string {
  return `${materialId}:${path ?? ""}`;
}

function materialItemTitle(item: MaterialShelfItemView): string {
  return item.fullDisplayName;
}
