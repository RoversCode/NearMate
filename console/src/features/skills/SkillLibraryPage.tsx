import { Blocks, CheckCircle2, RefreshCw, Search, ToggleRight, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import type { Skill, SkillLibrarySummary } from "@/api/contracts/skills";
import type { ConsoleSettings } from "@/api/contracts/settings";
import { EmptyState } from "@/components/layout/EmptyState";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { cn } from "@/lib/utils";

import { SkillDetailDialog } from "./SkillDetailDialog";
import { SkillList } from "./SkillList";
import { useSkillLibrary } from "./useSkillLibrary";

type SkillStatusFilter = "all" | "enabled" | "usable" | "missing_deps";

/**
 * 描述技能库页面连接 Backend 所需的输入。
 *
 * Args:
 *   baseUrl: Backend 同源根地址。
 */
type SkillLibraryPageProps = {
  baseUrl: string;
  /** Skill 保存成功后刷新 Console 共享设置版本。 */
  onSettingsSnapshotRefresh?: (candidateSettings?: ConsoleSettings) => Promise<unknown>;
};

/**
 * 渲染 NearMate 后台工作拥有的 Skill 库。
 *
 * Args:
 *   baseUrl: Backend 同源根地址。
 *
 * Returns:
 *   包含可筛选汇总、搜索、分类、重新检测依赖、详情和全局开关的独立页面。
 */
export function SkillLibraryPage({ baseUrl, onSettingsSnapshotRefresh }: SkillLibraryPageProps): JSX.Element {
  const controller = useSkillLibrary(baseUrl, onSettingsSnapshotRefresh);
  const [searchText, setSearchText] = useState("");
  const [selectedCategory, setSelectedCategory] = useState("all");
  const [statusFilter, setStatusFilter] = useState<SkillStatusFilter>("all");
  const [selectedSkillId, setSelectedSkillId] = useState<string | null>(null);
  const skills = controller.snapshot?.skills ?? [];
  const categories = useMemo(
    () => Array.from(new Set(skills.map(skill => skill.category))).sort((left, right) => left.localeCompare(right, "zh-CN")),
    [skills]
  );

  useEffect(() => {
    // 清单刷新后分类可能被移除；回到“全部”能避免原生 select 显示空值却筛出空列表。
    if (selectedCategory !== "all" && !categories.includes(selectedCategory)) {
      setSelectedCategory("all");
    }
  }, [categories, selectedCategory]);

  const filteredSkills = useMemo(
    () => filterSkills(skills, searchText, selectedCategory, statusFilter),
    [searchText, selectedCategory, skills, statusFilter]
  );
  const selectedSkill = skills.find(skill => skill.id === selectedSkillId) ?? null;
  const isSyncing = controller.requestState === "loading";

  return (
    <section aria-busy={isSyncing} className="space-y-5">
      <PageHeader
        actions={controller.snapshot !== null ? (
          <Button
            disabled={isSyncing || controller.updatingSkillId !== null}
            onClick={controller.retry}
            size="sm"
            type="button"
            variant="outline"
          >
            <RefreshCw aria-hidden="true" className={isSyncing ? "animate-spin" : undefined} />
            {isSyncing ? "正在检测…" : "重新检测"}
          </Button>
        ) : undefined}
        description="查看并控制 NearMate 后台工作可使用的产品 Skill。开关只影响之后新建的任务。"
        title="技能库"
      />

      {controller.snapshot !== null ? (
        <SkillSummary
          activeFilter={statusFilter}
          onSelectFilter={(nextFilter) =>
            setStatusFilter(current => (current === nextFilter && nextFilter !== "all" ? "all" : nextFilter))
          }
          summary={controller.snapshot.summary}
        />
      ) : null}

      {controller.updateErrorMessage !== null ? (
        <InlineBanner message={controller.updateErrorMessage} onRetry={controller.retry} tone="error" />
      ) : null}
      {controller.requestState === "failed" && controller.updateErrorMessage === null ? (
        <InlineBanner
          message={controller.loadErrorMessage ?? "读取技能库失败"}
          onRetry={controller.retry}
          tone="error"
        />
      ) : null}
      {controller.updateWarningMessage !== null ? (
        <InlineBanner message={controller.updateWarningMessage} tone="warning" />
      ) : null}

      {controller.snapshot !== null && controller.snapshot.issues.length > 0 ? (
        <div className="rounded-lg border border-warning/30 bg-warning/5 px-4 py-3" role="alert">
          <p className="break-words text-sm font-medium text-warning">
            {controller.snapshot.issues.length} 个 Skill 清单未能加载
          </p>
          <ul className="mt-1 space-y-1 break-words text-xs text-muted-foreground">
            {controller.snapshot.issues.map(issue => (
              <li key={`${issue.name}:${issue.message}`}>{issue.name}：{issue.message}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {controller.snapshot !== null && skills.length > 0 ? (
        <div className="flex flex-col gap-3 rounded-lg border bg-card p-3 sm:flex-row sm:items-center">
          <label className="relative min-w-0 flex-1">
            <span className="sr-only">搜索 Skill</span>
            <Search aria-hidden="true" className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              className="pl-9"
              onChange={event => setSearchText(event.target.value)}
              placeholder="搜索名称、能力、分类或 ID"
              type="search"
              value={searchText}
            />
          </label>
          <label className="flex items-center gap-2 text-sm text-muted-foreground sm:w-56">
            <span className="shrink-0">分类</span>
            <Select
              aria-label="Skill 分类"
              onChange={event => setSelectedCategory(event.target.value)}
              value={selectedCategory}
            >
              <option value="all">全部分类</option>
              {categories.map(category => (
                <option key={category} value={category}>{category}</option>
              ))}
            </Select>
          </label>
        </div>
      ) : null}

      {controller.snapshot === null && controller.requestState === "loading" ? (
        <EmptyState icon={Blocks}>正在读取技能库，请稍候。</EmptyState>
      ) : null}

      {controller.snapshot !== null && skills.length === 0 ? (
        <EmptyState icon={Blocks}>当前还没有可展示的产品 Skill。</EmptyState>
      ) : null}

      {controller.snapshot !== null && skills.length > 0 && filteredSkills.length === 0 ? (
        <EmptyState icon={Search}>
          <p>没有符合当前筛选条件的 Skill。</p>
          <Button
            className="mt-3"
            onClick={() => {
              setSearchText("");
              setSelectedCategory("all");
              setStatusFilter("all");
            }}
            type="button"
            variant="outline"
          >
            清空筛选
          </Button>
        </EmptyState>
      ) : null}

      {filteredSkills.length > 0 ? (
        <SkillList
          onOpenSkill={skill => setSelectedSkillId(skill.id)}
          onToggleSkill={(skillId, enabled) => { void controller.setSkillEnabled(skillId, enabled); }}
          areTogglesDisabled={isSyncing}
          skills={filteredSkills}
          updatingSkillId={controller.updatingSkillId}
        />
      ) : null}

      {selectedSkill !== null ? (
        <SkillDetailDialog
          baseUrl={baseUrl}
          isLibraryLoading={isSyncing}
          isUpdating={controller.updatingSkillId === selectedSkill.id}
          onClose={() => setSelectedSkillId(null)}
          onRefreshLibrary={controller.retry}
          onToggleSkill={(enabled) => { void controller.setSkillEnabled(selectedSkill.id, enabled); }}
          skill={selectedSkill}
          statusErrorMessage={
            controller.updateErrorMessage
              ?? (controller.requestState === "failed" ? (controller.loadErrorMessage ?? "读取技能库失败") : null)
          }
          statusWarningMessage={controller.updateWarningMessage}
          toggleDisabled={isSyncing || controller.updatingSkillId !== null}
        />
      ) : null}
    </section>
  );
}

/**
 * 渲染总数、偏好开启、下一任务可用和依赖缺失四项可点击筛选总览。
 *
 * Args:
 *   summary: 已与 Skill 列表核对一致的数量汇总。
 *   activeFilter: 当前选中的状态筛选。
 *   onSelectFilter: 点击汇总项时切换快捷筛选。
 *
 * Returns:
 *   可按状态一键筛选的响应式按钮组（仅使用合法 phrasing 子节点）。
 */
function SkillSummary({
  summary,
  activeFilter,
  onSelectFilter
}: {
  summary: SkillLibrarySummary;
  activeFilter: SkillStatusFilter;
  onSelectFilter(filter: SkillStatusFilter): void;
}): JSX.Element {
  const items: Array<{
    id: SkillStatusFilter;
    label: string;
    value: number;
    icon: typeof Blocks;
    className: string;
  }> = [
    { id: "all", label: "全部 Skill", value: summary.total, icon: Blocks, className: "text-primary" },
    { id: "enabled", label: "已开启", value: summary.enabled, icon: ToggleRight, className: "text-foreground" },
    { id: "usable", label: "下一任务可用", value: summary.usable, icon: CheckCircle2, className: "text-success" },
    { id: "missing_deps", label: "依赖缺失", value: summary.total - summary.ready, icon: TriangleAlert, className: "text-warning" }
  ];

  return (
    <div
      aria-label="按状态筛选 Skill"
      className="grid overflow-hidden rounded-lg border bg-card sm:grid-cols-2 lg:grid-cols-4"
      role="group"
    >
      {items.map((item, index) => {
        const Icon = item.icon;
        const isActive = activeFilter === item.id;
        const dividerClassName = [
          "",
          "border-t sm:border-l sm:border-t-0",
          "border-t lg:border-l lg:border-t-0",
          "border-t sm:border-l lg:border-t-0"
        ][index];
        return (
          <button
            aria-pressed={isActive}
            className={cn(
              "flex items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              dividerClassName,
              isActive && "bg-accent/60"
            )}
            key={item.label}
            onClick={() => onSelectFilter(item.id)}
            type="button"
          >
            <Icon aria-hidden="true" className={`size-4 shrink-0 ${item.className}`} />
            <span className="block">
              <span className="block text-xs text-muted-foreground">{item.label}</span>
              <span className="block text-lg font-semibold tabular-nums" data-summary-value={item.label}>
                {item.value}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * 根据搜索词、分类和状态快捷筛选得到稳定顺序的可见 Skill。
 *
 * Args:
 *   skills: Backend 已排好顺序的完整 Skill 列表。
 *   searchText: 用户输入的名称、能力或 ID 关键词。
 *   category: 当前分类；all 表示不限制分类。
 *   statusFilter: 汇总卡选中的状态筛选。
 *
 * Returns:
 *   保留原顺序并匹配摘要、场景、输入和输出的 Skill 列表。
 */
function filterSkills(
  skills: Skill[],
  searchText: string,
  category: string,
  statusFilter: SkillStatusFilter
): Skill[] {
  const normalizedSearch = searchText.trim().toLocaleLowerCase("zh-CN");
  return skills.filter(skill => {
    if (statusFilter === "enabled" && !skill.enabled) {
      return false;
    }
    if (statusFilter === "usable" && !skill.usable) {
      return false;
    }
    if (statusFilter === "missing_deps" && skill.ready) {
      return false;
    }
    if (category !== "all" && skill.category !== category) {
      return false;
    }
    if (!normalizedSearch) {
      return true;
    }
    return [
      skill.name,
      skill.summary,
      skill.category,
      skill.id,
      ...skill.trigger_scenarios,
      ...skill.inputs,
      ...skill.outputs
    ]
      .some(value => value.toLocaleLowerCase("zh-CN").includes(normalizedSearch));
  });
}
