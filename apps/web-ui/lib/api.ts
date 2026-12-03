import axios from "axios"

const isBrowser = typeof window !== "undefined"
const browserBaseUrl = "/"
const serverBaseUrl =
  process.env.BFF_INTERNAL_URL || process.env.NEXT_PUBLIC_BFF_URL || "http://127.0.0.1:14000"
const PLANT_STORAGE_KEY = "hariom_active_plant"

export function getStoredPlant() {
  if (!isBrowser) return null
  try { return window.localStorage.getItem(PLANT_STORAGE_KEY) } catch { return null }
}

export function setStoredPlant(plantId: string | null) {
  if (!isBrowser) return
  try {
    if (!plantId) window.localStorage.removeItem(PLANT_STORAGE_KEY)
    else window.localStorage.setItem(PLANT_STORAGE_KEY, plantId)
  } catch { /* Storage is an optional preference, never an authentication dependency. */ }
}

/** Download links are plain <a href>, so they cannot carry the X-Plant-ID header the services
 * require; put the active plant in the query string instead (every service accepts plant_id there). */
export function downloadUrl(path: string) {
  const plant = getStoredPlant()
  if (!plant || plant === "ALL") return path
  return `${path}${path.includes("?") ? "&" : "?"}plant_id=${encodeURIComponent(plant)}`
}

function withPlantHeader(plantId?: string) {
  if (!plantId) return undefined
  return {
    headers: {
      "X-Plant-ID": plantId,
    },
  }
}

export const api = axios.create({
  baseURL: isBrowser ? browserBaseUrl : serverBaseUrl,
  withCredentials: true,
  timeout: 30000,
  headers: {
    "Content-Type": "application/json",
  },
})

api.interceptors.request.use((config) => {
  const headers = (config.headers || {}) as any
  const plantId = getStoredPlant()
  if (plantId && !headers["X-Plant-ID"]) {
    headers["X-Plant-ID"] = plantId
  }

  config.headers = headers
  return config
})

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const status = error?.response?.status
    const requestUrl = String(error?.config?.url || "")
    const isAuthRoute = requestUrl.includes("/api/auth/login") || requestUrl.includes("/api/auth/me")

    if (status === 401 && !isAuthRoute) {
      if (isBrowser && window.location.pathname !== "/login") {
        // A downstream rejection must not bounce a still-valid session forever.
        const controller = new AbortController()
        const timer = window.setTimeout(() => controller.abort(), 10000)
        try {
          const session = await fetch("/api/auth/me", { credentials: "include", cache: "no-store", signal: controller.signal })
          if (session.status === 401) {
            await fetch("/api/auth/logout", { method: "POST", credentials: "include", signal: controller.signal })
            window.location.assign(`/login?reason=access_changed&next=${encodeURIComponent(window.location.pathname + window.location.search)}`)
          } else if (session.ok && error.response) {
            error.response.data = { detail: "This service could not verify your access. Your sign-in is still valid. Refresh or contact Owner/Admin." }
          }
        } catch { /* A network outage must not become a redirect loop. */ }
        finally { window.clearTimeout(timer) }
      }
    }

    // A save sent while "All plants" is chosen (the Owner/Admin read-only view, owner decision 3 Nov 2026):
    // every service refuses it; say in one plain line what to do instead of the service's wording.
    const detail = error?.response?.data?.detail
    if (status === 400 && error.response && typeof detail === "string" && ALL_PLANTS_WRITE.test(detail)) {
      error.response.data = { ...error.response.data, detail: PICK_ONE_PLANT, code: "PICK_ONE_PLANT" }
    }

    return Promise.reject(error)
  },
)

const ALL_PLANTS_WRITE = /select one concrete plant|ALL scope is read-only/i
export const PICK_ONE_PLANT = "All plants is view-only. Pick one plant at the top, then save again."

export const authApi = {
  login: async (email: string, password: string) => {
    return api.post("/api/auth/login", { email, password })
  },
  logout: async () => {
    return api.post("/api/auth/logout")
  },
  me: () => api.get("/api/auth/me"),
  users: () => api.get("/api/auth/users"),
  user: (id: string) => api.get(`/api/auth/users/${id}`),
  createUser: (data: any) => api.post("/api/auth/users", data),
  updateUser: (id: string, data: any) => api.put(`/api/auth/users/${id}`, data),
  deleteUser: (id: string) => api.delete(`/api/auth/users/${id}`),
  getRoles: () => api.get("/api/auth/roles"),
  getRoleMatrix: () => api.get("/api/auth/roles/matrix"),
  getNotifications: (params?: any) => api.get("/api/auth/notifications", { params }),
  getNotificationUnreadCount: () => api.get("/api/auth/notifications/unread-count"),
  markAllNotificationsRead: () => api.post("/api/auth/notifications/mark-all-read"),
  markNotificationRead: (id: string) => api.post(`/api/auth/notifications/${id}/read`),
  markNotificationUnread: (id: string) => api.post(`/api/auth/notifications/${id}/unread`),
  markNotificationsRead: (ids: string[]) => api.post("/api/auth/notifications/read", { ids }),
  recordNotificationActionResult: (id: string, data: { key: string; ok: boolean; message: string }) =>
    api.post(`/api/auth/notifications/${id}/action-result`, data),
  getNotificationSummary: () => api.get("/api/auth/notifications/summary"),
  getPlants: () => api.get("/api/auth/plants"),
  createPlant: (data: any) => api.post("/api/auth/plants", data),
  updatePlant: (id: string, data: any) => api.patch(`/api/auth/plants/${id}`, data),
  deletePlant: (id: string) => api.delete(`/api/auth/plants/${id}`),
}

export const dashboardApi = {
  getOverview: () => api.get("/api/analytics/dashboard/overview"),
}

function analyticsParams(
  startOrParams?: string | Record<string, any>,
  endDate?: string,
  plant?: string,
) {
  if (typeof startOrParams === "object" && startOrParams !== null) {
    return startOrParams
  }
  if (typeof startOrParams === "string" || typeof endDate === "string" || typeof plant === "string") {
    return {
      ...(startOrParams ? { start_date: startOrParams } : {}),
      ...(endDate ? { end_date: endDate } : {}),
      ...(plant ? { plant } : {}),
    }
  }
  return undefined
}

export const analyticsApi = {
  getDashboardOverview: (params?: any) =>
    api.get("/api/analytics/dashboard/overview", { params: analyticsParams(params) }),
  getDashboardOwner: (params?: any) =>
    api.get("/api/analytics/dashboard/owner", { params: analyticsParams(params) }),
  getOwnerPack: (params?: any) =>
    api.get("/api/analytics/reports/owner-pack", { params: analyticsParams(params) }),
  getProductionReport: (params?: any) =>
    api.get("/api/analytics/reports/production", { params: analyticsParams(params) }),
  getSalesReport: (params?: any) =>
    api.get("/api/analytics/reports/sales", { params: analyticsParams(params) }),
  getQualityReport: (params?: any) =>
    api.get("/api/analytics/reports/quality", { params: analyticsParams(params) }),
  getDispatchReport: (params?: any) =>
    api.get("/api/analytics/reports/dispatch", { params: analyticsParams(params) }),
  getInventoryHealthReport: (params?: any) =>
    api.get("/api/analytics/reports/inventory-health", { params: analyticsParams(params) }),
  getPlantCompareReport: (params?: any) =>
    api.get("/api/analytics/reports/plant-compare", { params: analyticsParams(params) }),
  getExceptionReport: (params?: any) =>
    api.get("/api/analytics/reports/exceptions", { params: analyticsParams(params) }),
  getProductionTrends: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/production/trends", { params: analyticsParams(startOrParams, endDate, plant) }),
  getShrinkAnalysis: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/production/shrink", { params: analyticsParams(startOrParams, endDate, plant) }),
  getScrapAnalysis: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/production/scrap", { params: analyticsParams(startOrParams, endDate, plant) }),
  getInventoryValuation: (params?: any) =>
    api.get("/api/analytics/inventory/valuation", { params: analyticsParams(params) }),
  getSalesTrends: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/dispatch/sales-trends", { params: analyticsParams(startOrParams, endDate, plant) }),
  getSupplierLoss: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/loss/supplier-loss", { params: analyticsParams(startOrParams, endDate, plant) }),
  getWinderEfficiency: (startOrParams?: any, endDate?: string, plant?: string) =>
    api.get("/api/analytics/production/winder", { params: analyticsParams(startOrParams, endDate, plant) }),
}

export const masterApi = {
  // Owner/Admin: copy materials, customers, suppliers and the tool list into another plant (3 Nov 2026).
  copyCommonMasters: (data: { source_plant_id: string; target_plant_id: string; dry_run: boolean }) => api.post("/api/master/copy-common", data),
  getPapers: (params?: any) => api.get("/api/master/papers", { params }),
  createPaper: (data: any) => api.post("/api/master/papers", data),
  updatePaper: (id: string, data: any) => api.put(`/api/master/papers/${id}`, data),
  deletePaper: (id: string) => api.delete(`/api/master/papers/${id}`),

  getAdhesives: (params?: any) => api.get("/api/master/adhesives", { params }),
  createAdhesive: (data: any) => api.post("/api/master/adhesives", data),
  updateAdhesive: (id: string, data: any) => api.put(`/api/master/adhesives/${id}`, data),
  deleteAdhesive: (id: string) => api.delete(`/api/master/adhesives/${id}`),

  getParchments: (params?: any) => api.get("/api/master/parchments", { params }),
  createParchment: (data: any) => api.post("/api/master/parchments", data),
  updateParchment: (id: string, data: any) => api.put(`/api/master/parchments/${id}`, data),
  deleteParchment: (id: string) => api.delete(`/api/master/parchments/${id}`),
  getParchmentVendors: (params?: any) => api.get("/api/master/parchment/vendors", { params }),
  createParchmentVendor: (data: any) => api.post("/api/master/parchment/vendors", data),
  updateParchmentVendor: (id: string, data: any) => api.put(`/api/master/parchment/vendors/${id}`, data),
  deleteParchmentVendor: (id: string) => api.delete(`/api/master/parchment/vendors/${id}`),

  getTubeSizes: (params?: any) => api.get("/api/master/tube-sizes", { params }),
  createTubeSize: (data: any) => api.post("/api/master/tube-sizes", data),
  updateTubeSize: (id: string, data: any) => api.put(`/api/master/tube-sizes/${id}`, data),
  deleteTubeSize: (id: string) => api.delete(`/api/master/tube-sizes/${id}`),

  getMandrels: (params?: any) => api.get("/api/master/mandrels", { params }),
  createMandrel: (data: any) => api.post("/api/master/mandrels", data),
  updateMandrel: (id: string, data: any) => api.put(`/api/master/mandrels/${id}`, data),
  deleteMandrel: (id: string) => api.delete(`/api/master/mandrels/${id}`),

  getMachines: (params?: any) => api.get("/api/production/machines", { params }),
  createMachine: (data: any) => api.post("/api/production/machines", data),
  updateMachine: (id: string, data: any) => api.put(`/api/production/machines/${id}`, data),
  deleteMachine: (id: string) => api.delete(`/api/production/machines/${id}`),

  getCustomers: (params?: any) => api.get("/api/master/customers", { params }),
  createCustomer: (data: any) => api.post("/api/master/customers", data),
  updateCustomer: (id: string, data: any) => api.put(`/api/master/customers/${id}`, data),
  deleteCustomer: (id: string) => api.delete(`/api/master/customers/${id}`),
  getCustomerContacts: (customerId: string) => api.get(`/api/master/customers/${customerId}/contacts`),
  createCustomerContact: (customerId: string, data: any) => api.post(`/api/master/customers/${customerId}/contacts`, data),
  updateCustomerContact: (customerId: string, contactId: string, data: any) =>
    api.put(`/api/master/customers/${customerId}/contacts/${contactId}`, data),
  deleteCustomerContact: (customerId: string, contactId: string) =>
    api.delete(`/api/master/customers/${customerId}/contacts/${contactId}`),
  getContactDirectory: () => api.get("/api/master/contact-directory"),

  getSuppliers: (params?: any) => api.get("/api/master/suppliers", { params }),
  createSupplier: (data: any) => api.post("/api/master/suppliers", data),
  updateSupplier: (id: string, data: any) => api.put(`/api/master/suppliers/${id}`, data),
  deleteSupplier: (id: string) => api.delete(`/api/master/suppliers/${id}`),
  getVendors: (params?: any) => api.get("/api/master/vendors", { params }),
  createVendor: (data: any) => api.post("/api/master/vendors", data),
  updateVendor: (id: string, data: any) => api.put(`/api/master/vendors/${id}`, data),
  deleteVendor: (id: string) => api.delete(`/api/master/vendors/${id}`),
  getVendorContacts: (vendorId: string) => api.get(`/api/master/vendors/${vendorId}/contacts`),
  createVendorContact: (vendorId: string, data: any) => api.post(`/api/master/vendors/${vendorId}/contacts`, data),
  updateVendorContact: (vendorId: string, contactId: string, data: any) =>
    api.put(`/api/master/vendors/${vendorId}/contacts/${contactId}`, data),
  // Shop-floor masters
  getEmployees: (params?: any) => api.get("/api/master/employees", { params }),
  createEmployee: (data: any) => api.post("/api/master/employees", data),
  updateEmployee: (id: string, data: any) => api.put(`/api/master/employees/${id}`, data),
  deleteEmployee: (id: string) => api.delete(`/api/master/employees/${id}`),
  getShifts: (params?: any) => api.get("/api/master/shifts", { params }),
  createShift: (data: any) => api.post("/api/master/shifts", data),
  updateShift: (id: string, data: any) => api.put(`/api/master/shifts/${id}`, data),
  deleteShift: (id: string) => api.delete(`/api/master/shifts/${id}`),
  getHolidays: (params?: any) => api.get("/api/master/holidays", { params }),
  createHoliday: (data: any) => api.post("/api/master/holidays", data),
  updateHoliday: (id: string, data: any) => api.put(`/api/master/holidays/${id}`, data),
  deleteHoliday: (id: string) => api.delete(`/api/master/holidays/${id}`),
  getReasonCodes: (params?: any) => api.get("/api/master/reason-codes", { params }),
  createReasonCode: (data: any) => api.post("/api/master/reason-codes", data),
  updateReasonCode: (id: string, data: any) => api.put(`/api/master/reason-codes/${id}`, data),
  deleteReasonCode: (id: string) => api.delete(`/api/master/reason-codes/${id}`),

  deleteVendorContact: (vendorId: string, contactId: string) =>
    api.delete(`/api/master/vendors/${vendorId}/contacts/${contactId}`),

  getPackagingBoxes: (params?: any) => api.get("/api/master/packaging/boxes", { params }),
  createPackagingBox: (data: any) => api.post("/api/master/packaging/boxes", data),
  updatePackagingBox: (id: string, data: any) => api.put(`/api/master/packaging/boxes/${id}`, data),
  deletePackagingBox: (id: string) => api.delete(`/api/master/packaging/boxes/${id}`),

  getPackagingPlasticSheets: (params?: any) => api.get("/api/master/packaging/plastic-sheets", { params }),
  createPackagingPlasticSheet: (data: any) => api.post("/api/master/packaging/plastic-sheets", data),
  updatePackagingPlasticSheet: (id: string, data: any) => api.put(`/api/master/packaging/plastic-sheets/${id}`, data),
  deletePackagingPlasticSheet: (id: string) => api.delete(`/api/master/packaging/plastic-sheets/${id}`),

  getPackagingFadda: (params?: any) => api.get("/api/master/packaging/fadda", { params }),
  createPackagingFadda: (data: any) => api.post("/api/master/packaging/fadda", data),
  updatePackagingFadda: (id: string, data: any) => api.put(`/api/master/packaging/fadda/${id}`, data),
  deletePackagingFadda: (id: string) => api.delete(`/api/master/packaging/fadda/${id}`),

  getTools: (params?: any) => api.get("/api/master/tools", { params }),
  /** Add every tool named in saved specification sheets that the Tool master lacks. */
  backfillToolsFromSpecs: () => api.post("/api/master/tools/backfill-from-specs", {}),
  getToolCategories: () => api.get("/api/master/tools/categories"),
  getToolOptions: (params?: any) => api.get("/api/master/tools/options", { params }),
  createToolOption: (data: any) => api.post("/api/master/tools/options", data),
  updateToolOption: (id: string, data: any) => api.put(`/api/master/tools/options/${id}`, data),
  getToolLogs: (params?: any) => api.get("/api/master/tools/logs", { params }),
  getToolReport: (params?: any) => api.get("/api/master/tools/report", { params }),
  createTool: (data: any) => api.post("/api/master/tools", data),
  updateTool: (id: string, data: any) => api.put(`/api/master/tools/${id}`, data),
  updateToolStatus: (id: string, data: any) => api.post(`/api/master/tools/${id}/status`, data),
  logToolUsage: (data: any) => api.post("/api/master/tools/log-usage", data),
  deleteTool: (id: string) => api.delete(`/api/master/tools/${id}`),
}

export const specApi = {
  getSpecs: (params?: any, plantId?: string) =>
    api.get("/api/spec/specifications", { ...(withPlantHeader(plantId) || {}), params }),
  createSpec: (data: any, plantId?: string) => api.post("/api/spec/specifications", data, withPlantHeader(plantId)),
  getSpec: (id: string) => api.get(`/api/spec/specifications/${id}`),
  updateSpec: (id: string, data: any, plantId?: string) =>
    api.put(`/api/spec/specifications/${id}`, data, withPlantHeader(plantId)),
  submitSpecForReview: (id: string, plantId?: string) =>
    api.post(`/api/spec/specifications/${id}/submit-review`, {}, withPlantHeader(plantId)),
  approveSpec: (id: string, data: any, plantId?: string) =>
    api.post(`/api/spec/specifications/${id}/approve`, data, withPlantHeader(plantId)),
  obsoleteSpec: (id: string, data?: any, plantId?: string) =>
    api.post(`/api/spec/specifications/${id}/obsolete`, data ?? {}, withPlantHeader(plantId)),
  upsertSpecQcProfile: (id: string, data: any, plantId?: string) =>
    api.put(`/api/spec/specifications/${id}/qc-profile`, data, withPlantHeader(plantId)),
  approveSpecQcProfile: (id: string, data: any, plantId?: string) =>
    api.post(`/api/spec/specifications/${id}/qc-profile/approve`, data, withPlantHeader(plantId)),
  previewQcProfileAssign: (data: any, plantId?: string) =>
    api.post("/api/spec/specifications/qc-profile/assign-preview", data, withPlantHeader(plantId)),
  applyQcProfileAssign: (data: any, plantId?: string) =>
    api.post("/api/spec/specifications/qc-profile/assign", data, withPlantHeader(plantId)),
  updateSpecFinalLimits: (id: string, data: any, plantId?: string) =>
    api.put(`/api/spec/specifications/${id}/final-limits`, data, withPlantHeader(plantId)),
  getQcParameterDictionary: () => api.get("/api/spec/qc-parameter-dictionary"),
  getConstants: () => api.get("/api/spec/constants"),
  getDefaults: (plantId?: string) => api.get("/api/spec/defaults", withPlantHeader(plantId)),
  updateDefaults: (data: any, plantId?: string) => api.put("/api/spec/defaults", data, withPlantHeader(plantId)),
  getSpecFields: () => api.get("/api/spec/spec-fields"),
  createSpecField: (data: any, plantId?: string) => api.post("/api/spec/spec-fields", data, withPlantHeader(plantId)),
  createRecipe: (specId: string, data: any, plantId?: string) =>
    api.post(`/api/spec/recipes/${specId}`, data, withPlantHeader(plantId)),
  updateRecipe: (recipeId: string, data: any, plantId?: string) =>
    api.put(`/api/spec/recipes/${recipeId}`, data, withPlantHeader(plantId)),
  getRecipesForSpec: (specId: string) => api.get(`/api/spec/recipes/spec/${specId}`),
  getRecipe: (recipeId: string) => api.get(`/api/spec/recipes/${recipeId}`),
  addRecipeLayer: (recipeId: string, data: any, plantId?: string) =>
    api.post(`/api/spec/recipes/${recipeId}/layers`, data, withPlantHeader(plantId)),
  createTrial: (recipeId: string, data: any, plantId?: string) =>
    api.post(`/api/spec/trials/${recipeId}`, data, withPlantHeader(plantId)),
  getTrials: (recipeId: string) => api.get(`/api/spec/trials/${recipeId}`),
  calculateYield: (specId: string, tubeLengthMm: number) =>
    api.get(`/api/spec/calculate/yield/${specId}`, { params: { tube_length_mm: tubeLengthMm } }),
  calculateWeight: (recipeId: string) => api.get(`/api/spec/calculate/weight/${recipeId}`),
  calculateBom: (recipeId: string, tubeLengthMm: number, tubeOdMm: number) =>
    api.get(`/api/spec/calculate/bom/${recipeId}`, { params: { tube_length_mm: tubeLengthMm, tube_od_mm: tubeOdMm } }),
  calculatePreview: (data: any, plantId?: string) =>
    api.post("/api/spec/calculate/preview", data, withPlantHeader(plantId)),
}

export const salesApi = {
  /** The order page's one history: the order's own events and every event of its job cards, newest first. */
  getOrderHistory: (orderId: string, plantId?: string) => api.get(`/api/sales/orders/${orderId}/history`, withPlantHeader(plantId)),
  getOrders: (params?: any) => api.get("/api/sales/orders", { params }),
  getOrderAggregates: () => api.get("/api/sales/orders/aggregates"),
  getPendingOrders: (params?: any) => api.get("/api/sales/orders/pending", { params }),
  exportPendingOrders: (params?: any) => api.get("/api/sales/orders/pending/export", { params, responseType: "blob" }),
  getOrderDeliverySchedules: (id: string) => api.get(`/api/sales/orders/${id}/delivery-schedules`),
  holdOrder: (id: string, data: { reason_code: string; note?: string }, plantId?: string) => api.post(`/api/sales/orders/${id}/hold`, data, withPlantHeader(plantId)),
  /** Lift a customer hold with an "Order hold lifted" (ORDER_RESUME) reason code (1 Nov 2026). */
  resumeOrder: (id: string, data: { reason_code: string; reason_note?: string }, plantId?: string) => api.post(`/api/sales/orders/${id}/resume`, data, withPlantHeader(plantId)),
  /** Cancel the whole order (nothing released or dispatched yet) with an "Order cancel / short close" reason code. */
  cancelOrder: (id: string, data: { reason_code: string; note?: string }, plantId?: string) =>
    api.post(`/api/sales/orders/${id}/cancel`, data, withPlantHeader(plantId)),
  /** Drop the balance not yet released; released job cards finish and the order then closes. */
  shortCloseOrder: (id: string, data: { reason_code: string; note?: string }, plantId?: string) =>
    api.post(`/api/sales/orders/${id}/short-close`, data, withPlantHeader(plantId)),
  previewOrderDeliverySchedules: (id: string, data: any) => api.post(`/api/sales/orders/${id}/delivery-schedules/preview`, data),
  commitOrderDeliverySchedules: (id: string, data: any) => api.post(`/api/sales/orders/${id}/delivery-schedules/commit`, data),
  patchOrderDeliverySchedule: (orderId: string, scheduleId: string, data: any) =>
    api.patch(`/api/sales/orders/${orderId}/delivery-schedules/${scheduleId}`, data),
  previewScheduleEntirePo: (id: string, data: any) => api.post(`/api/sales/orders/${id}/schedule-entire-po/preview`, data),
  commitScheduleEntirePo: (id: string, data: any) => api.post(`/api/sales/orders/${id}/schedule-entire-po/commit`, data),
  moveDeliverySchedule: (id: string, data: any) => api.post(`/api/sales/orders/${id}/delivery-schedules/group-move`, data),
  createOrder: (data: any) => api.post("/api/sales/orders", data),
  getOrder: (id: string) => api.get(`/api/sales/orders/${id}`),
  getOrderTimeline: (id: string) => api.get(`/api/sales/orders/${id}/timeline`),
  updateOrder: (id: string, data: any) => api.put(`/api/sales/orders/${id}`, data),
  approveOrder: (id: string, plantId?: string) => api.post(`/api/sales/orders/${id}/approve`, {}, withPlantHeader(plantId)),
  releaseOrder: (id: string, plantId?: string) => api.post(`/api/sales/orders/${id}/release`, {}, withPlantHeader(plantId)),
  releaseOrderLine: (lineId: string, data: any, plantId?: string) => api.post(`/api/sales/orders/lines/${lineId}/release`, data, withPlantHeader(plantId)),
  getDeliveryCalendar: (params: { date_from: string; date_to: string }) => api.get(`/api/sales/orders/delivery-calendar`, { params }),
  releaseLinesBulk: (rows: any[], plantId?: string) => api.post(`/api/sales/orders/release-bulk`, rows, withPlantHeader(plantId)),
  updateLineColors: (lineId: string, colorSplits: Array<{ color: string; color_id?: string | null; qty: number }>) =>
    api.put(`/api/sales/orders/lines/${lineId}/colors`, { color_splits: colorSplits }),
}

function clampPlanningListParams(params?: any) {
  if (!params || typeof params !== "object" || Array.isArray(params)) return params
  const next = { ...params }
  if (next.limit !== undefined && next.limit !== null) {
    const parsed = Number(next.limit)
    if (Number.isFinite(parsed)) {
      next.limit = Math.min(500, Math.max(1, Math.trunc(parsed)))
    }
  }
  return next
}

export const productionApi = {
  getJobs: () => api.get("/api/production/jobs"),
  createJob: (data: any) => api.post("/api/production/jobs", data),
  getJobPrintCard: (id: string) => api.get(`/api/production/jobs/${id}/print-card`),
  getJobLoss: (id: string) => api.get(`/api/production/jobs/${id}/loss`),
  getJobSummary: (id: string) => api.get(`/api/production/jobs/${id}/summary`),
  updateJob: (id: string, data: any) => api.put(`/api/production/jobs/${id}`, data),
  validateJob: (id: string, data: any) => api.post(`/api/production/jobs/${id}/validate`, data),
  closeJob: (id: string, data: any) => api.post(`/api/production/jobs/${id}/close`, data),
  addReel: (jobId: string, data: any) => api.post(`/api/production/jobs/${jobId}/reels`, data),
  getReels: (jobId: string) => api.get(`/api/production/jobs/${jobId}/reels`),
  getMachines: (params?: any, plantId?: string) =>
    api.get("/api/production/machines", { params, ...(withPlantHeader(plantId) || {}) }),
  createPlanningSalesOrder: (data: any) => api.post("/api/production/sales-orders", data),
  preflightSalesOrderRelease: (salesOrderId: string, data: any, plantId?: string) =>
    api.post(`/api/production/sales-orders/${salesOrderId}/release-preflight`, data, withPlantHeader(plantId)),
  releaseSyncSalesOrder: (salesOrderId: string, data: any, plantId?: string) =>
    api.post(`/api/production/sales-orders/${salesOrderId}/release-sync`, data, withPlantHeader(plantId)),
  createPlanningJobCard: (data: any) => api.post("/api/production/job-cards", data),
  getPlanningJobCards: (params?: any, plantId?: string) => api.get("/api/production/job-cards", { params: clampPlanningListParams(params), ...(withPlantHeader(plantId) || {}) }),
  getJobCardAggregates: () => api.get("/api/production/job-cards/aggregates"),
  getPendingJobCardsByOrder: () => api.get("/api/production/job-cards/pending-by-order"),
  exportJobCards: (params?: any) => api.get("/api/production/job-cards/export", { params, responseType: "blob" }),
  getPlanningJobCard: (id: string, plantId?: string) => api.get(`/api/production/job-cards/${id}`, withPlantHeader(plantId)),
  getStageTimeReconciliation: (params?: any) => api.get("/api/production/planning/time-reconciliation", { params }),
  getJobCardGenealogy: (id: string) => api.get(`/api/production/genealogy/job-cards/${id}`),
  getPlanningQueue: (params: {
    stage: string
    plan_date?: string
    include_unscheduled?: boolean
    plant_id?: string
  }) => api.get("/api/production/planning/queues", { params }),
  getPlanningBoard: (params: {
    stage?: string
    plan_date?: string
    include_unscheduled?: boolean
    plant_id?: string
  }) => api.get("/api/production/planning/board", { params }),
  movePlanningBoard: (data: any) => api.post("/api/production/planning/board/move", data),
  splitPlanningSegment: (data: any) => api.post("/api/production/planning/board/split", data),
  getJobCardLifecycle: (jobCardId: string, plantId?: string) => api.get(`/api/production/job-cards/${jobCardId}/lifecycle`, withPlantHeader(plantId)),
  // Reasons are master codes (owner decision 4): reason_code + reason_note; `reason` carries "Label — note".
  amendJobCard: (jobCardId: string, data: { planned_qty?: number; parchment_color?: string; parchment_color_id?: string | null; reason?: string; reason_code?: string; reason_note?: string }) =>
    api.post(`/api/production/job-cards/${jobCardId}/amend`, data),
  splitJobCard: (jobCardId: string, data: { qty: number; reason?: string; reason_code?: string; reason_note?: string; request_id?: string }) => api.post(`/api/production/job-cards/${jobCardId}/split`, data),
  forceCloseJobCard: (jobCardId: string, data: { reason?: string; reason_code: string; reason_note?: string }) => api.post(`/api/production/job-cards/${jobCardId}/force-close`, data),
  postRunningEntry: (jobCardId: string, data: any) => api.post(`/api/production/job-cards/${jobCardId}/running-entry`, data),
  emergencyInsert: (data: { job_card_id: string; machine_id: string; plan_date: string; shift_code: string; reason?: string; reason_code: string; reason_note?: string }) =>
    api.post("/api/production/planning/emergency-insert", data),
  // The trail needs one plant: under "All Visible Plants" send the order's own plant.
  getOrderTrail: (salesOrderId: string, plantId?: string) =>
    api.get(`/api/production/planning/order-trail`, { params: { sales_order_id: salesOrderId }, ...withPlantHeader(plantId) }),
  getWinderLoad: () => api.get("/api/production/planning/winder-load"),
  sweepMissedSlots: () => api.post("/api/production/planning/missed-slots/sweep", {}),
  getMissedSlots: (params?: { include_resolved?: boolean }) => api.get("/api/production/planning/missed-slots", { params }),
  reorderPlanningQueue: (data: any) => api.patch("/api/production/planning/queues/reorder", data),
  assignMachine: (jobCardId: string, data: any) => api.post(`/api/production/job-cards/${jobCardId}/assign-machine`, data),
  postStageOutput: (jobCardId: string, data: any) => api.post(`/api/production/job-cards/${jobCardId}/stage-output`, data),
  /** Old-form card (no stage closed yet) moves to batch entry: same flow as every new card. */
  switchToBatchEntry: (jobCardId: string, plantId?: string) => api.post(`/api/production/job-cards/${jobCardId}/batch-entry`, {}, withPlantHeader(plantId)),
  /** Each floor run against the slot the planner gave it (Reports › Plan vs actual). */
  getPlanVsActual: (params: { date_from?: string; date_to?: string; stage?: string }) => api.get("/api/production/reports/plan-vs-actual", { params }),
  /** Planned slots of a period against the floor log, machine load, queues and what needs action (Planning overview). */
  getPlanningOverview: (params: { date_from?: string; date_to?: string; stages?: string }) => api.get("/api/production/planning/overview", { params }),
  /** How well the plan held for a period (Reports › Planning performance). */
  getPlanningReport: (params: { date_from?: string; date_to?: string; stages?: string }) => api.get("/api/production/reports/planning", { params }),
  /** One card's planner slots and what the floor logged in each (read-only). */
  getJobCardPlan: (jobCardId: string, plantId?: string) => api.get(`/api/production/job-cards/${jobCardId}/plan`, withPlantHeader(plantId)),
  /** One card's history, newest first: release, plan, runs, QC (with flags), holds, closes, splits, edits, dispatch. */
  getJobCardHistory: (jobCardId: string, plantId?: string) => api.get(`/api/production/job-cards/${jobCardId}/history`, withPlantHeader(plantId)),
  /** QC readings outside their band, stage by stage (flagged, never held). */
  getQcFlags: (params?: { date_from?: string; date_to?: string; stage?: string; job_card_id?: string }) => api.get("/api/production/quality/flags", { params }),
  /** Several queue cards onto the board at once; all or nothing, in the order given. */
  movePlanningBulk: (moves: any[]) => api.post("/api/production/planning/board/move-bulk", { moves }),
  listPlannerViews: (stage?: string) => api.get("/api/production/planning/views", { params: stage ? { stage } : undefined }),
  createPlannerView: (data: { name: string; scope: "PERSONAL" | "PLANT"; stage?: string | null; filters: Record<string, any>; position?: number }) => api.post("/api/production/planning/views", data),
  updatePlannerView: (viewId: string, data: { name: string; scope: "PERSONAL" | "PLANT"; stage?: string | null; filters: Record<string, any>; position?: number }) => api.patch(`/api/production/planning/views/${viewId}`, data),
  deletePlannerView: (viewId: string) => api.delete(`/api/production/planning/views/${viewId}`),
  postStageOutputsBatch: (jobCardId: string, data: { entries: any[]; request_id: string }) => api.post(`/api/production/job-cards/${jobCardId}/stage-outputs/batch`, data),
  retryFgInward: (jobCardId: string) => api.post(`/api/production/job-cards/${jobCardId}/fg-inward/retry`, {}),
  getQualityInspections: (params?: any) => api.get("/api/production/quality/inspections", { params }),
  getJobQcTemplate: (jobCardId: string, params?: any, plantId?: string) =>
    api.get(`/api/production/quality/job-cards/${jobCardId}/template`, { params, ...(withPlantHeader(plantId) || {}) }),
  completeJobCardQc: (jobCardId: string, data: any, plantId?: string) =>
    api.post(`/api/production/quality/job-cards/${jobCardId}/complete`, data, withPlantHeader(plantId)),
  attachJobCardQcProfile: (jobCardId: string, data: { expected_revision?: number }, plantId?: string) =>
    api.post(`/api/production/quality/job-cards/${jobCardId}/attach-qc-profile`, data, withPlantHeader(plantId)),
  getQualitySummary: () => api.get("/api/production/quality/summary"),
  // In-process QC queue: batches whose stage QC is not accepted yet (next stage waits on them).
  getInProcessQcDue: (params?: { limit?: number }) => api.get("/api/production/entries/qc-due", { params }),
  getQcInstruments: (plantId?: string) => api.get("/api/production/quality/instruments", withPlantHeader(plantId)),
  upsertQcInstrument: (data: any, plantId?: string) => api.post("/api/production/quality/instruments", data, withPlantHeader(plantId)),
  getProductionQualityAnalytics: (params?: { date_from?: string; date_to?: string }) =>
    api.get("/api/production/quality/analytics", { params }),
  createQualityInspection: (data: any, plantId?: string) =>
    api.post("/api/production/quality/inspections", data, withPlantHeader(plantId)),
  createSupervisorQualityInspection: (data: any, plantId?: string) =>
    api.post("/api/production/quality/supervisor/inspections", data, withPlantHeader(plantId)),
  createEodQualityInspection: (data: any, plantId?: string) =>
    api.post("/api/production/quality/eod/inspections", data, withPlantHeader(plantId)),
  importQualityInspections: (data: any, plantId?: string) =>
    api.post("/api/production/quality/inspections/import", data, withPlantHeader(plantId)),
  createLegacyQualityInspection: (data: any, plantId?: string) =>
    api.post("/api/production/quality/legacy/inspections", data, withPlantHeader(plantId)),
  getQualityHolds: (params?: any) => api.get("/api/production/quality/holds", { params }),
  createQualityHold: (data: any, plantId?: string) =>
    api.post("/api/production/quality/holds", data, withPlantHeader(plantId)),
  // A release needs a QC_RELEASE code (owner decision 4); `reason` carries the legacy "Label — note".
  releaseQualityHold: (holdId: string, plantId?: string, data?: { reason_code?: string; reason_note?: string; reason?: string; disposition?: string; affected_qty?: number }) =>
    api.post(`/api/production/quality/holds/${holdId}/release`, data ?? {}, withPlantHeader(plantId)),

  getJobCards: (params?: any) => api.get("/api/production/jobs", { params }),
  createJobCard: (data: any) => api.post("/api/production/job-cards", data),
  updateJobCard: (id: string, data: any) => api.put(`/api/production/jobs/${id}`, data),
  validateJobCard: (id: string, data: any) => api.post(`/api/production/jobs/${id}/validate`, data),
  closeJobCard: (id: string, data: any) => api.post(`/api/production/jobs/${id}/close`, data),
  addReelIssue: (jobId: string, data: any) => api.post(`/api/production/jobs/${jobId}/reels`, data),
  getShiftMaterialLedger: (params?: any) => api.get("/api/production/shift-material-ledger", { params }),
  getShiftMaterialRetally: (params?: any) => api.get("/api/production/shift-material-retally", { params }),
  getPlantRetallySummary: (params?: any) => api.get("/api/production/plant-retally-summary", { params }),
  getMonthlyMaterialSummary: (params?: any) => api.get("/api/production/monthly-material-summary", { params }),
  getMonthlyCloseState: (params?: any) => api.get("/api/production/monthly-close-state", { params }),
  getMonthlyCloseHistory: (params?: any) => api.get("/api/production/monthly-close-history", { params }),
  createShiftMaterialLedger: (data: any) => api.post("/api/production/shift-material-ledger", data),
  importMonthlyActuals: (payload: any, plantId?: string) =>
    api.post("/api/production/import-monthly-actuals", payload, withPlantHeader(plantId)),
  approveMonthlyClose: (payload: any, plantId?: string) =>
    api.post("/api/production/approve-monthly-close", payload, withPlantHeader(plantId)),
  // Lifecycle gap endpoints
  getPeriodState: (month: string, plantId?: string) =>
    api.get(`/api/production/period-state/${month}`, withPlantHeader(plantId)),
  getCountConsumption: (month: string, plantId?: string) =>
    api.get(`/api/production/count-consumption/${month}`, withPlantHeader(plantId)),
  getWeeklyDrift: (params: { week_start: string }, plantId?: string) =>
    api.get("/api/production/weekly-drift", { ...withPlantHeader(plantId), params }),
  getBooksState: (plantId?: string) =>
    api.get("/api/production/books-state", withPlantHeader(plantId)),
  // Operations honesty endpoints
  shortCloseJobCard: (jobCardId: string, data: any, plantId?: string) =>
    api.post(`/api/production/operations/short-close/${jobCardId}`, data, withPlantHeader(plantId)),
  listShortCloses: (params?: any, plantId?: string) =>
    api.get("/api/production/operations/short-close", { params, ...(withPlantHeader(plantId) || {}) }),
  logDowntime: (data: any, plantId?: string) =>
    api.post("/api/production/operations/downtime", data, withPlantHeader(plantId)),
  updateDowntime: (downtimeId: string, data: any, plantId?: string) =>
    api.put(`/api/production/operations/downtime/${downtimeId}`, data, withPlantHeader(plantId)),
  listDowntime: (params?: any, plantId?: string) =>
    api.get("/api/production/operations/downtime", { params, ...(withPlantHeader(plantId) || {}) }),
  listHolds: (plantId?: string) =>
    api.get("/api/production/operations/short-close/holds", withPlantHeader(plantId)),
  resolveHold: (shortCloseId: string, data: any, plantId?: string) =>
    api.post(`/api/production/operations/short-close/${shortCloseId}/resolve-hold`, data, withPlantHeader(plantId)),
  listRescheduleQueue: (plantId?: string) =>
    api.get("/api/production/operations/downtime/reschedule-queue", withPlantHeader(plantId)),
  updateRescheduleStatus: (downtimeId: string, data: any, plantId?: string) =>
    api.put(`/api/production/operations/downtime/${downtimeId}/reschedule-status`, data, withPlantHeader(plantId)),
  getDataEntryLag: (params?: any, plantId?: string) =>
    api.get("/api/production/operations/data-entry-lag", { params, ...(withPlantHeader(plantId) || {}) }),
  // Per-plant tolerance settings
  getToleranceSettings: (plantId?: string) =>
    api.get("/api/production/tolerance-settings", withPlantHeader(plantId)),
  putToleranceSettings: (payload: any, plantId?: string) =>
    api.put("/api/production/tolerance-settings", payload, withPlantHeader(plantId)),
}

/**
 * Writes for one lot go to that lot's own plant. Owners usually browse "All plants", a read-only
 * scope on the services, so issue / QC / slitting from that view would otherwise be refused.
 */
const onPlant = (plantId?: string | null) => (plantId ? { headers: { "X-Plant-ID": String(plantId) } } : undefined)

export const inventoryApi = {
  getPackingSettings: (plantId?: string | null) => api.get("/api/inventory/packing-settings", onPlant(plantId)),
  savePackingSettings: (data: { packing_auto_consume: boolean }, plantId?: string | null) => api.put("/api/inventory/packing-settings", data, onPlant(plantId)),
  getItems: () => api.get("/api/inventory/items"),
  /** Create the stock item for every master that has none (safe to repeat; never changes items). */
  syncMasterItems: () => api.post("/api/inventory/items/sync-masters", {}),
  createItem: (data: any) => api.post("/api/inventory/items", data),
  updateItem: (id: string, data: any) => api.put(`/api/inventory/items/${id}`, data),
  upsertItemQualityProfile: (id: string, data: any) => api.put(`/api/inventory/items/${id}/quality-profile`, data),
  copyItemQualityTemplate: (id: string, data?: any) => api.post(`/api/inventory/items/${id}/quality-profile/copy-template`, data || {}),
  approveItemQualityProfile: (id: string, data: any) => api.post(`/api/inventory/items/${id}/quality-profile/approve`, data),
  adjustItemQualityTolerances: (id: string, data: { expected_revision: number; adjustments: Array<{ code: string; min: number | null; max: number | null }>; note?: string }) =>
    api.put(`/api/inventory/items/${id}/quality-profile/tolerances`, data),
  deleteItem: (id: string) => api.delete(`/api/inventory/items/${id}`),
  getBalances: () => api.get("/api/inventory/balance"),
  getItemBalance: (itemId: string) => api.get(`/api/inventory/balance/${itemId}`),
  getTransactions: (params?: any) => api.get("/api/inventory/ledger", { params }),
  getStockStatement: (params?: any) => api.get("/api/inventory/stock-control/statement", { params }),
  getOpeningLoads: () => api.get("/api/inventory/stock-control/opening-loads"),
  createOpeningLoad: (data: any) => api.post("/api/inventory/stock-control/opening-loads", data),
  getStockCertifications: () => api.get("/api/inventory/stock-control/certifications"),
  createStockCertification: (data: any) => api.post("/api/inventory/stock-control/certifications", data),
  getStockCertification: (id: string) => api.get(`/api/inventory/stock-control/certifications/${id}`),
  updateStockCertification: (id: string, data: any) => api.patch(`/api/inventory/stock-control/certifications/${id}`, data),
  refreshStockCertification: (id: string) => api.post(`/api/inventory/stock-control/certifications/${id}/refresh`, {}),
  certifyStockCertification: (id: string, data?: any) => api.post(`/api/inventory/stock-control/certifications/${id}/certify`, data || {}),
  postStockCertificationVariance: (id: string) =>
    api.post(`/api/inventory/stock-control/certifications/${id}/post-variance`, {}),
  getAdjustmentVouchers: () => api.get("/api/inventory/stock-control/adjustment-vouchers"),
  createAdjustmentVoucher: (data: any) => api.post("/api/inventory/stock-control/adjustment-vouchers", data),
  postAdjustmentVoucher: (id: string) => api.post(`/api/inventory/stock-control/adjustment-vouchers/${id}/post`, {}),
  getCarryForwards: () => api.get("/api/inventory/stock-control/carry-forwards"),
  createCarryForward: (id: string, data?: any) => api.post(`/api/inventory/stock-control/certifications/${id}/carry-forward`, data || {}),
  getLocations: () => api.get("/api/inventory/locations"),
  createLocation: (data: any) => api.post("/api/inventory/locations", data),
  receiveToolAssets: (data: any) => api.post("/api/inventory/tools/receipts", data),
  getToolAssets: (params?: any) => api.get("/api/inventory/tools/assets", { params }),
  getToolAsset: (id: string) => api.get(`/api/inventory/tools/assets/${id}`),
  getToolAssetReport: () => api.get("/api/inventory/tools/report"),
  moveToolAsset: (id: string, data: any) => api.post(`/api/inventory/tools/assets/${id}/move`, data),
  issueToolAsset: (id: string, data: any) => api.post(`/api/inventory/tools/assets/${id}/issue`, data),
  recordToolUsage: (id: string, data: any) => api.post(`/api/inventory/tools/assets/${id}/usage`, data),
  returnToolAsset: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/return`, data || {}),
  grindingOutToolAsset: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/grinding-out`, data || {}),
  grindingReturnToolAsset: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/grinding-return`, data || {}),
  maintainToolAsset: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/maintenance`, data || {}),
  completeToolMaintenance: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/maintenance-complete`, data || {}),
  scrapToolAsset: (id: string, data?: any) => api.post(`/api/inventory/tools/assets/${id}/scrap`, data || {}),
  getInventoryHealthSummary: () => api.get("/api/inventory/health/summary"),
  notifyMrpShortage: (data: any) => api.post("/api/inventory/mrp/notify-shortage", data),
  getInventoryStatusSummary: () => api.get("/api/inventory/health/status-summary"),
  getInventoryLocationOccupancy: () => api.get("/api/inventory/health/location-occupancy"),
  getInventoryAging: () => api.get("/api/inventory/health/aging"),
  getInventoryGenealogyExceptions: () => api.get("/api/inventory/health/genealogy-exceptions"),
  getValuationSummary: () => api.get("/api/inventory/valuation/summary"),
  getValuationReels: () => api.get("/api/inventory/valuation/reels"),
  createTransaction: ({ plantId, ...data }: any) => api.post("/api/inventory/issue", data, onPlant(plantId)),
  createInward: (data: any) => api.post("/api/inventory/inward", data),
  getInwardStockAsOn: (params?: any) => api.get("/api/inventory/inward/stock-as-on", { params }),
  createIssue: (data: any) => api.post("/api/inventory/issue", data),
  issueBatchToWip: (data: any) => api.post("/api/inventory/stock-moves/wip-issue", data),
  createFgInward: (data: any) => api.post("/api/inventory/fg-inward", data),
  createDispatch: (data: any, plantId?: string) => api.post("/api/inventory/dispatch", data, withPlantHeader(plantId)),
  getReservations: (params?: any) => api.get("/api/inventory/reservations", { params }),
  createReservation: (data: any) => api.post("/api/inventory/reservations", data),
  releaseReservation: (id: string) => api.post(`/api/inventory/reservations/${id}/release`, {}),
  consumeReservation: (id: string, data: any) => api.post(`/api/inventory/reservations/${id}/consume`, data),
  getLotAvailability: (itemId: string, specId?: string) =>
    api.get("/api/inventory/lots/availability", { params: { item_id: itemId, spec_id: specId } }),
  createReelInward: (data: any) => api.post("/api/inventory/reels/inward", data),
  getReels: (params?: any) => api.get("/api/inventory/reels", { params }),
  getReel: (id: string) => api.get(`/api/inventory/reels/${id}`),
  createReelScan: (id: string, data: any) => api.post(`/api/inventory/reels/${id}/scan`, data),
  getAdhesiveBarrelTypes: (params?: { supplier_id?: string; include_inactive?: boolean }, plantId?: string) =>
    api.get("/api/inventory/adhesive-barrels/types", { params, ...withPlantHeader(plantId) }),
  createAdhesiveBarrelType: (data: any, plantId?: string) =>
    api.post("/api/inventory/adhesive-barrels/types", data, withPlantHeader(plantId)),
  updateAdhesiveBarrelType: (id: string, data: any, plantId?: string) =>
    api.put(`/api/inventory/adhesive-barrels/types/${id}`, data, withPlantHeader(plantId)),
  disableAdhesiveBarrelType: (id: string, plantId?: string) =>
    api.delete(`/api/inventory/adhesive-barrels/types/${id}`, withPlantHeader(plantId)),
  getAdhesiveEmptyWeights: (params?: { month?: string; supplier_id?: string; include_inactive?: boolean }, plantId?: string) =>
    api.get("/api/inventory/adhesive-barrels/empty-weights", { params, ...withPlantHeader(plantId) }),
  upsertAdhesiveEmptyWeight: (data: any, plantId?: string) =>
    api.put("/api/inventory/adhesive-barrels/empty-weights", data, withPlantHeader(plantId)),
  getAdhesiveEmptyWeightHistory: (barrelTypeId: string, plantId?: string) =>
    api.get(`/api/inventory/adhesive-barrels/empty-weights/history/${barrelTypeId}`, withPlantHeader(plantId)),
  getReelScans: (id: string, params?: any) => api.get(`/api/inventory/reels/${id}/scans`, { params }),
  getBatchLabel: (id: string) => api.get(`/api/inventory/labels/batches/${encodeURIComponent(id)}`),
  getReelLabel: (id: string) => api.get(`/api/inventory/labels/reels/${encodeURIComponent(id)}`),
  /** A typed lot / AT / vendor reel / old mark / GRN number to its lots and reels in this plant (any case or spacing, or a unique part). */
  findByNumber: (params: { code: string; kind?: "ALL" | "LOT" | "REEL"; limit?: number }) => api.get("/api/inventory/labels/find", { params }),
  createReelIssue: ({ plantId, ...data }: any) => api.post("/api/inventory/reel-issues", data, onPlant(plantId)),
  /** Parchment to the floor by colour and kg; the oldest cleared coils are used (client 2026-10-26). */
  issueParchmentByWeight: ({ plantId, ...data }: { item_id: string; qty_kg: number; notes?: string; request_id?: string; plantId?: string }) =>
    api.post("/api/inventory/reel-issues/by-weight", data, onPlant(plantId)),
  getReelIssues: (params?: any) => api.get("/api/inventory/reel-issues", { params }),
  closeReelIssue: (id: string, { plantId, ...data }: any) => api.post(`/api/inventory/reel-issues/${id}/close`, data, onPlant(plantId)),
  recordSlittingCard: (id: string, { plantId, ...data }: { coils_made: number; wastage_kg: number; coil_width_mm?: number; slit_date?: string; shift?: string; operator_name?: string; notes?: string; correction_reason?: string; plantId?: string }) =>
    api.post(`/api/inventory/reel-issues/${id}/slitting-card`, data, onPlant(plantId)),
  getSlittingReport: (params: { date_from: string; date_to: string }) => api.get("/api/inventory/reel-issues/slitting-report", { params }),
  slitCoil: (data: any) => api.post("/api/inventory/reels/slit", data),
  getQualityTemplates: (params?: any) => api.get("/api/inventory/quality/templates", { params }),
  // Inward QC standards: QC owns the parameter list per material type; Masters own the bands.
  getQualityStandardTypes: () => api.get("/api/inventory/quality/standards/types"),
  getQualityStandardParameters: (materialType: string) =>
    api.get("/api/inventory/quality/standards/parameters", { params: { material_type: materialType, include_inactive: true } }),
  createQualityStandardParameter: (data: { material_type: string; label: string; unit?: string; input_type?: string; options?: string[]; required?: boolean }) =>
    api.post("/api/inventory/quality/standards/parameters", data),
  updateQualityStandardParameter: (id: string, data: { label?: string; unit?: string; input_type?: string; options?: string[]; required?: boolean; sort_order?: number; active?: boolean }) =>
    api.put(`/api/inventory/quality/standards/parameters/${id}`, data),
  getQualityStandardTolerances: (materialType: string) => api.get("/api/inventory/quality/standards/tolerances", { params: { material_type: materialType } }),
  saveQualityStandardTolerances: (data: {
    material_type: string
    scope: "TYPE" | "GROUP" | "SUBGROUP" | "ITEM"
    scope_key?: string
    lines: Array<{ parameter_key: string; mode: "RANGE" | "PLUS_MINUS" | "PERCENT" | "AT_LEAST" | "AT_MOST"; min_value?: number | null; max_value?: number | null; tolerance_value?: number | null }>
    /** Why (optional): a QC_RULE_CHANGE code from Masters › Reason codes and its note (owner decision 4). */
    reason_code?: string
    reason_note?: string
    nominals?: Record<string, number | null>
    material_group?: string | null
  }) => api.put("/api/inventory/quality/standards/tolerances", data),
  getQualityStandardScope: (params: { material_type: string; scope: string; scope_key?: string; group?: string; subgroup?: string }) =>
    api.get("/api/inventory/quality/standards/scope", { params }),
  saveQualityStandardItem: (itemId: string, data: { material_group?: string | null; material_subgroup?: string | null; qc_nominals?: Record<string, number | null> }) =>
    api.put(`/api/inventory/quality/standards/items/${itemId}`, data),
  getQualityStandardHistory: (materialType?: string) => api.get("/api/inventory/quality/standards/history", { params: materialType ? { material_type: materialType } : {} }),
  upsertQualityTemplate: (data: any) => api.post("/api/inventory/quality/templates", data),
  getPendingQuality: () => api.get("/api/inventory/quality/pending"),
  getInventoryQualityInspections: (params?: any) => api.get("/api/inventory/quality/inspections", { params }),
  getInventoryQualityConcessions: (params?: any) => api.get("/api/inventory/quality/concessions", { params }),
  createInventoryQualityInspection: ({ plantId, ...data }: any) => api.post("/api/inventory/quality/inspections", data, onPlant(plantId)),
  createInventoryQualityConcession: ({ plantId, ...data }: any) => api.post("/api/inventory/quality/concessions", data, onPlant(plantId)),
  // Incoming QC by bill (6 Nov 2026): bill cards, one bill, weigh-in rows, re-weigh a lot.
  getIncomingBills: (params?: { tab?: string; q?: string; lot?: string }) => api.get("/api/inventory/quality/incoming/bills", { params }),
  getIncomingBill: (key: string, plantId?: string) => api.get(`/api/inventory/quality/incoming/bills/${encodeURIComponent(key)}`, onPlant(plantId)),
  saveIncomingBillEntries: (key: string, rows: any[], plantId?: string) =>
    api.post(`/api/inventory/quality/incoming/bills/${encodeURIComponent(key)}/entries`, { rows }, onPlant(plantId)),
  reweighIncomingLot: (entityType: string, entityId: string, data: any, plantId?: string) =>
    api.post(`/api/inventory/quality/lots/${entityType}/${entityId}/reweigh`, data, onPlant(plantId)),
  /** Change a saved incoming QC decision (29 Nov 2026): QC, the plant head or the owner, with a reason. */
  changeIncomingDecision: (key: string, data: any, plantId?: string) =>
    api.post(`/api/inventory/quality/incoming/bills/${encodeURIComponent(key)}/change-decision`, data, onPlant(plantId)),
  getIncomingQualityAnalytics: (params?: { date_from?: string; date_to?: string }) =>
    api.get("/api/inventory/quality/analytics", { params }),
  returnRejectedLotToSupplier: ({ plantId, ...data }: { entity_type: string; entity_id: string; reason?: string; reason_code?: string; reason_note?: string; return_reference?: string; plantId?: string }) =>
    api.post("/api/inventory/quality/rejected-lots/return-to-supplier", data, onPlant(plantId)),
  getCustomerRejections: (params?: any) => api.get("/api/inventory/quality/customer-rejections", { params }),
  createCustomerRejection: (data: any) => api.post("/api/inventory/quality/customer-rejections", data),
  lookupDispatchForReturn: (dispatchRef: string) =>
    api.get("/api/inventory/quality/customer-rejections/dispatch-lookup", { params: { dispatch_ref: dispatchRef } }),
  disposeCustomerRejection: (id: string, data: any) =>
    api.post(`/api/inventory/quality/customer-rejections/${id}/disposition`, data),
  // Lifecycle gap endpoints
  createManualFgInward: (data: any, plantId?: string) =>
    api.post("/api/inventory/fg-inward/manual", data, withPlantHeader(plantId)),
  postOpeningFromCarryForward: (cfId: string, plantId?: string) =>
    api.post(`/api/inventory/stock-control/carry-forwards/${cfId}/post-opening`, {}, withPlantHeader(plantId)),
  getTransactionsAggregateByItem: (params: { start_date: string; end_date: string; transaction_types?: string }, plantId?: string) =>
    api.get("/api/inventory/transactions/aggregate-by-item", { ...withPlantHeader(plantId), params }),
}

export const purchaseApi = {
  getMaterialDemand: (params: { as_of_date: string; horizon_end: string }) => api.get("/api/purchase/material-demand", { params }),
  createPaperItems: (paperIds: string[]) => api.post("/api/purchase/material-demand/create-paper-items", { paper_ids: paperIds }),
  createMaterialItems: (materials: Array<{ material_class: string; code: string }>) => api.post("/api/purchase/material-demand/create-material-items", { materials }),
  previewManualReceipt: (data: any) => api.post("/api/purchase/v2/manual-receipts/preview", data),
  createManualReceipt: (data: any) => api.post("/api/purchase/v2/manual-receipts", data),
  approveManualReceipt: (id: string, data: any) => api.post(`/api/purchase/v2/receipts/${id}/approve-manual`, data),
  getOrders: (params?: { q?: string; status?: string; limit?: number; offset?: number }) => api.get("/api/purchase/orders", { params }),
  getOrder: (id: string) => api.get(`/api/purchase/orders/${id}`),
  orderPdfUrl: (id: string, revision?: number) => downloadUrl(`/api/purchase/orders/${id}/pdf${revision ? `?revision_no=${revision}` : ""}`),
  createOrder: (data: any) => api.post("/api/purchase/orders", data),
  submitOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/submit`, data),
  approveOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/approve`, data),
  rejectOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/reject`, data),
  reviseOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/revisions`, data),
  getOrderHistory: (id: string) => api.get(`/api/purchase/orders/${id}/history`),
  shortCloseOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/short-close`, data),
  cancelOrder: (id: string, data: any) => api.post(`/api/purchase/orders/${id}/cancel`, data),
  getReceipts: () => api.get("/api/purchase/receipts"),
  updateSchedule: (id: string, data: any) => api.patch(`/api/purchase/schedules/${id}`, data),
  getSchedules: () => api.get("/api/purchase/schedules"),
  commitSchedules: (poId: string, data: any) => api.post(`/api/purchase/orders/${poId}/schedules`, data),
  allocateReceiptSchedule: (lineId: string, data: any) =>
    api.post(`/api/purchase/receipt-lines/${lineId}/allocate-schedule`, data),
  getReceivableLines: (params?: any) => api.get("/api/purchase/v2/receivable-lines", { params }),
  previewReceipt: (data: any) => api.post("/api/purchase/v2/receipts/preview", data),
  createReceipt: (data: any) => api.post("/api/purchase/v2/receipts", data),
  getGovernedReceipt: (id: string) => api.get(`/api/purchase/v2/receipts/${id}`),
  getGovernedReceipts: (params?: Record<string, unknown>) => api.get("/api/purchase/v2/receipts", { params }),
  attachReceiptInvoice: (id: string, data: any) => api.post(`/api/purchase/v2/receipts/${id}/attach-invoice`, data),
  getDiscrepancies: (params?: any) => api.get("/api/purchase/v2/discrepancies", { params }),
  actOnDiscrepancy: (id: string, data: any) => api.post(`/api/purchase/v2/discrepancies/${id}/action`, data),
  getDebitNotes: () => api.get("/api/purchase/v2/debit-notes"),
  debitNotePdfUrl: (id: string) => downloadUrl(`/api/purchase/v2/debit-notes/${id}/pdf`),
  createDebitNote: (data: any) => api.post("/api/purchase/v2/debit-notes", data),
  actOnDebitNote: (id: string, data: any) => api.post(`/api/purchase/v2/debit-notes/${id}/action`, data),
  settleDebitNote: (id: string, data: any) => api.post(`/api/purchase/v2/debit-notes/${id}/settlements`, data),
  // Weight check of a bill (6 Nov 2026): Weight differences on Invoice differences, Owner decision, plant limits.
  getWeightVariances: (params?: Record<string, unknown>) => api.get("/api/purchase/v2/weight-variances", { params }),
  decideWeightVariance: (id: string, data: { decision: "MAKE_DEBIT_NOTE" | "SKIP"; reason_code?: string; reason_note?: string; expected_version?: number }, plantId?: string) =>
    api.post(`/api/purchase/v2/weight-variances/${id}/decide`, data, onPlant(plantId)),
  getPlantSettings: (plantId?: string) => api.get("/api/purchase/v2/plant-settings", onPlant(plantId)),
  savePlantSettings: (data: { weight_short_notify_kg: number; weight_short_auto_kg: number; expected_version: number }, plantId?: string) =>
    api.put("/api/purchase/v2/plant-settings", data, onPlant(plantId)),
  getStockPolicies: () => api.get("/api/purchase/v2/stock-alert-policies"),
  createStockPolicy: (data: any) => api.post("/api/purchase/v2/stock-alert-policies", data),
  activateStockPolicy: (id: string, data: any) => api.post(`/api/purchase/v2/stock-alert-policies/${id}/activate`, data),
  getStockAlerts: (params?: any) => api.get("/api/purchase/v2/stock-alerts", { params }),
  evaluateStockAlerts: () => api.post("/api/purchase/v2/stock-alerts/evaluate", {}),
  actOnStockAlert: (id: string, data: any) => api.post(`/api/purchase/v2/stock-alerts/${id}/action`, data),
  getRmCosting: () => api.get("/api/purchase/v2/rm-costing"),
  getRmCostHistory: (itemId: string) => api.get(`/api/purchase/v2/rm-costing/${itemId}/history`),
  createRmCostDraft: (data: any) => api.post("/api/purchase/v2/rm-costing/drafts", data),
  activateRmCostVersion: (id: string, data: any) => api.post(`/api/purchase/v2/rm-costing/versions/${id}/activate`, data),
  restoreRmCostVersion: (id: string, data: any) => api.post(`/api/purchase/v2/rm-costing/versions/${id}/restore-as-draft`, data),
  labelJobPdfUrl: (id: string) => downloadUrl(`/api/purchase/v2/label-jobs/${id}/pdf`),
  createLabelJob: (data: any) => api.post("/api/purchase/v2/label-jobs", data),
  getLot: (id: string) => api.get(`/api/purchase/v2/lots/${id}`),
  registerPdfUrl: (name: string, paper: "A3" | "A4" = "A3") => downloadUrl(`/api/purchase/v2/registers/${name}/pdf?paper=${paper}`),
  getRegister: (name: string) => api.get(`/api/purchase/v2/registers/${name}`),
  registerExportUrl: (name: string, format: "csv" | "xlsx" = "xlsx") => downloadUrl(`/api/purchase/v2/registers/${name}/export.${format}`),
}

export const dispatchApi = {
  getReadyJobs: (plantId?: string) => api.get("/api/dispatch/ready-jobs", withPlantHeader(plantId)),
  getDispatch: (id: string, plantId?: string) => api.get(`/api/dispatch/${id}`, withPlantHeader(plantId)),
  getDispatchByJob: (jobCardId: string, draftsOnly = false, plantId?: string) => api.get(`/api/dispatch/by-job/${jobCardId}`, { ...withPlantHeader(plantId), params: { include_sealed: !draftsOnly } }),
  /** Every sealed challan of a card (a box card can ship in several), oldest first. */
  getSealedByJob: (jobCardId: string, plantId?: string) => api.get(`/api/dispatch/by-job/${jobCardId}/sealed`, withPlantHeader(plantId)),
  createOrUpdateDispatch: (data: any, plantId?: string) => api.post("/api/dispatch", data, withPlantHeader(plantId)),
}

export type NumberSeriesItem = {
  series_key: string
  service: "sales" | "production" | "inventory"
  label: string
  group_name: string
  description: string
  prefix: string
  separator: string
  reset_period: "MONTHLY" | "FINANCIAL_YEAR" | "YEARLY" | "DAILY" | "CONTINUOUS"
  include_year: boolean
  include_month: boolean
  include_day: boolean
  padding: number
  next_number: number
  preview: string
  updated_by?: string | null
  updated_at?: string | null
  version: number
}

export const numberSeriesApi = {
  list: (plantId?: string) => api.get<{ items: NumberSeriesItem[] }>("/api/system/number-series", withPlantHeader(plantId)),
  update: (
    seriesKey: string,
    data: {
      prefix: string
      separator: string
      reset_period: string
      include_year: boolean
      include_month: boolean
      include_day: boolean
      padding: number
      next_number?: number
    },
    plantId?: string,
  ) => api.put<NumberSeriesItem>(`/api/system/number-series/${encodeURIComponent(seriesKey)}`, data, withPlantHeader(plantId)),
}

export type WipStageRow = {
  stage_key: "WINDER_TO_OVEN" | "OVEN_TO_PROCESS" | "PROCESS_UNBOXED"
  label: string
  bamboos: number
  pcs: number
  weight_kg: number
  est_value_inr: number
  card_count: number
}

export type WipCardRow = {
  job_card_id: string
  job_card_no: string
  customer_name: string
  product_code: string
  size_label: string
  colour: string
  current_stage: string
  status: string
  released_qty: number
  pcs_per_bamboo: number
  tube_weight_g: number
  produced_winder_bamboos: number
  produced_oven_bamboos: number
  produced_process_pcs: number
  boxed_fg_pcs: number
  winder_wip_bamboos: number
  winder_wip_pcs: number
  winder_wip_kg: number
  winder_wip_value_inr: number
  oven_wip_bamboos: number
  oven_wip_pcs: number
  oven_wip_kg: number
  oven_wip_value_inr: number
  process_unboxed_pcs: number
  process_unboxed_kg: number
  process_unboxed_value_inr: number
  stuck_bamboos: number
  stuck_pcs: number
  stuck_kg: number
  est_wip_value_inr: number
  cost_per_pc_inr?: number
  cost_basis: string
  age_days: number
}

export type WipSummaryResponse = {
  generated_at: string
  rm_rates_available?: boolean
  totals: {
    cards_with_wip: number
    total_stuck_pcs: number
    total_stuck_bamboos: number
    total_stuck_kg: number
    total_est_value_inr: number
  }
  stages: WipStageRow[]
  cards: WipCardRow[]
}

export type FgAuditSessionSummary = {
  id: string
  audit_no: string
  audit_month: string
  status: "OPEN" | "COMPLETED" | "CANCELLED"
  expected_boxes: number
  expected_pcs: number
  expected_weight_kg: number
  verified_boxes: number
  verified_pcs: number
  verified_pct: number
  missing_boxes: number
  missing_pcs: number
  unexpected_scans: number
  reconciled_count: number
  notes?: string | null
  started_by?: string | null
  started_at?: string | null
  completed_by?: string | null
  completed_at?: string | null
}

export type FgAuditExpectedRow = {
  box_id: string
  box_code: string
  seq_no: number
  is_part: boolean
  qty: number
  weight_kg: number
  job_card_id: string
  job_card_no?: string | null
  customer_name: string
  product_code?: string | null
  colour: string
  size_label: string
  packed_at?: string | null
  qc_flagged: boolean
  state: "VERIFIED" | "MISSING" | "RECONCILED"
  verified: boolean
  scanned_by?: string | null
  scanned_at?: string | null
  reconciled: boolean
  reconcile_action?: string | null
  reconcile_label?: string | null
  reconcile_note?: string | null
  reconciled_by?: string | null
  reconciled_at?: string | null
}

export type FgAuditScanRow = {
  id: string
  box_id?: string | null
  box_code: string
  job_card_no?: string | null
  customer_name?: string | null
  product_code?: string | null
  qty: number
  weight_kg: number
  result: string
  scanned_by?: string | null
  scanned_at?: string | null
  reconciled: boolean
  reconcile_action?: string | null
  reconcile_note?: string | null
  reconciled_by?: string | null
  reconciled_at?: string | null
}

export type FgAuditDetail = FgAuditSessionSummary & {
  unreconciled_missing: number
  unreconciled_exceptions: number
  expected_rows: FgAuditExpectedRow[]
  exception_scans: FgAuditScanRow[]
  recent_scans: FgAuditScanRow[]
  by_job_card: Array<{
    job_card_id?: string | null
    job_card_no: string
    customer_name: string
    product_code: string
    colour: string
    size_label: string
    expected_boxes: number
    expected_pcs: number
    expected_weight_kg: number
    verified_boxes: number
    missing_boxes: number
    reconciled_boxes: number
  }>
  reconcile_actions: {
    missing: Array<{ code: string; label: string }>
    exception: Array<{ code: string; label: string }>
  }
}

export type FgAuditLedgerRow = {
  id: string
  session_id: string
  audit_no: string
  audit_month: string
  entry_type: string
  box_id?: string | null
  box_code?: string | null
  job_card_no?: string | null
  customer_name?: string | null
  product_code?: string | null
  delta_boxes: number
  delta_pcs: number
  delta_weight_kg: number
  reconcile_action?: string | null
  reconcile_label?: string | null
  reason_note?: string | null
  actor?: string | null
  occurred_at?: string | null
}

export const fgAuditApi = {
  getWipSummary: (plantId?: string) =>
    api.get<WipSummaryResponse>("/api/production/wip-summary", withPlantHeader(plantId)),
  listAudits: (plantId?: string) =>
    api.get<{
      live_packed_boxes: number
      live_packed_pcs: number
      open_session: FgAuditSessionSummary | null
      sessions: FgAuditSessionSummary[]
    }>("/api/production/fg-audits", withPlantHeader(plantId)),
  startAudit: (data: { audit_month?: string; notes?: string }, plantId?: string) =>
    api.post<FgAuditDetail>("/api/production/fg-audits", data, withPlantHeader(plantId)),
  getAudit: (sessionId: string, plantId?: string) =>
    api.get<FgAuditDetail>(`/api/production/fg-audits/${encodeURIComponent(sessionId)}`, withPlantHeader(plantId)),
  scanBox: (sessionId: string, code: string, plantId?: string) =>
    api.post<{ result: string; box_code: string; message: string; session: FgAuditDetail }>(
      `/api/production/fg-audits/${encodeURIComponent(sessionId)}/scan`,
      { code },
      withPlantHeader(plantId),
    ),
  reconcileItem: (
    sessionId: string,
    data: { target_type: "MISSING_BOX" | "EXCEPTION_SCAN"; box_code?: string; scan_id?: string; action: string; note: string },
    plantId?: string,
  ) =>
    api.post<FgAuditDetail>(
      `/api/production/fg-audits/${encodeURIComponent(sessionId)}/reconcile`,
      data,
      withPlantHeader(plantId),
    ),
  completeAudit: (sessionId: string, notes?: string, plantId?: string) =>
    api.post<FgAuditDetail>(
      `/api/production/fg-audits/${encodeURIComponent(sessionId)}/complete`,
      { notes },
      withPlantHeader(plantId),
    ),
  cancelAudit: (sessionId: string, plantId?: string) =>
    api.post<FgAuditSessionSummary>(
      `/api/production/fg-audits/${encodeURIComponent(sessionId)}/cancel`,
      {},
      withPlantHeader(plantId),
    ),
  listLedger: (params?: { month?: string; entry_type?: string; q?: string; limit?: number }, plantId?: string) =>
    api.get<{
      summary: {
        total_entries: number
        audits_signed_off: number
        reconciled_boxes: number
        net_delta_boxes: number
        net_delta_pcs: number
        net_delta_weight_kg: number
      }
      items: FgAuditLedgerRow[]
    }>("/api/production/fg-audits/ledger", { ...withPlantHeader(plantId), params }),
}
