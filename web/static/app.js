// Shared helpers. All data is written with textContent or escaped, never raw innerHTML from the server.
export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

export async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  let data = null;
  try { data = await response.json(); } catch { data = null; }
  if (!response.ok) {
    const detail = data && data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : response.statusText;
    throw new Error(detail);
  }
  return data;
}

export const STAGE_LABEL = {
  placed: "Placed", awaiting_confirmation: "Awaiting confirmation", address_fixed: "Address fixed",
  confirmed: "Confirmed", prepaid: "Prepaid", on_hold: "On hold", cancelled: "Cancelled", shipped: "Shipped",
  out_for_delivery: "Out for delivery", delivery_failed: "Delivery failed", rescue_scheduled: "Rescue scheduled",
  delivered: "Delivered", returned: "Returned (RTO)", needs_human: "Needs a person",
};

export function pill(cls, text) {
  return `<span class="pill ${esc(cls)}">${esc(text)}</span>`;
}

export function rupees(n) {
  return "₹" + Number(n || 0).toLocaleString("en-IN");
}
