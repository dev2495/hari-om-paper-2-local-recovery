"use client"

import { Suspense } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { CrudTable } from "@/components/common/crud-table"
import { AdhesiveForm } from "@/components/forms/master-forms"
import { EmptyBarrelWeightsPanel } from "@/components/masters/empty-barrel-weights-panel"
import { useAdhesives, useCreateAdhesive, useUpdateAdhesive, useDeleteAdhesive } from "@/hooks/use-master-data"
import { cn } from "@/lib/utils"

function AdhesivesContent() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const activeTab = searchParams?.get("tab") === "barrel-weights" ? "barrel-weights" : "varieties"

  const { data, isLoading } = useAdhesives({ include_inactive: true })
  const createMutation = useCreateAdhesive()
  const updateMutation = useUpdateAdhesive()
  const deleteMutation = useDeleteAdhesive()

  const columns = [
    { header: "Variety", accessorKey: "variety" },
    { header: "Code", accessorKey: "internal_code" },
    { header: "Solid %", accessorKey: "solid_content_percent" },
    { header: "Viscosity", accessorKey: "viscosity" },
    { header: "pH", accessorKey: "ph" },
  ]

  const switchTab = (tab: "varieties" | "barrel-weights") => {
    router.replace(tab === "barrel-weights" ? "/masters/adhesives?tab=barrel-weights" : "/masters/adhesives")
  }

  return (
    <div className="space-y-4">
      <div className="inline-flex rounded-xl border border-border bg-muted p-1" role="tablist" aria-label="Adhesives master views">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "varieties"}
          onClick={() => switchTab("varieties")}
          className={cn(
            "rounded-lg px-4 py-2 text-sm font-semibold transition",
            activeTab === "varieties" ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
        >
          Adhesive varieties
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "barrel-weights"}
          onClick={() => switchTab("barrel-weights")}
          data-testid="adhesives-tab-barrel-weights"
          className={cn(
            "rounded-lg px-4 py-2 text-sm font-semibold transition",
            activeTab === "barrel-weights" ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
        >
          Empty barrel weights (monthly)
        </button>
      </div>

      {activeTab === "barrel-weights" ? (
        <EmptyBarrelWeightsPanel />
      ) : (
        <CrudTable
          title="Adhesives"
          columns={columns}
          data={data}
          isLoading={isLoading}
          onAdd={(data) => createMutation.mutateAsync(data)}
          onEdit={(id, data) => updateMutation.mutateAsync({ id, data })}
          onDelete={(id) => deleteMutation.mutate(id)}
          FormComponent={AdhesiveForm}
          qcBand={(row) =>
            row?.internal_code
              ? {
                  materialType: "ADHESIVE",
                  scope: "ITEM",
                  scopeKey: String(row.internal_code),
                  title: `${row.internal_code}${row.name ? ` · ${row.name}` : ""}`,
                  subtitle: row.variety || undefined,
                  group: row.variety || null,
                  nominals: { viscosity: row.viscosity, solid_content: row.solid_content_percent, ph: row.ph },
                }
              : null
          }
        />
      )}
    </div>
  )
}

export default function AdhesivesPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading adhesives…</div>}>
      <AdhesivesContent />
    </Suspense>
  )
}
