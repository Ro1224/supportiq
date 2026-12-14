const COLORS = {
  critical: 'bg-red-100 text-red-700', high: 'bg-orange-100 text-orange-700', medium: 'bg-amber-100 text-amber-700',
  low: 'bg-slate-100 text-slate-600', open: 'bg-blue-100 text-blue-700', in_progress: 'bg-violet-100 text-violet-700',
  resolved: 'bg-emerald-100 text-emerald-700', closed: 'bg-slate-100 text-slate-500',
  active: 'bg-emerald-100 text-emerald-700', awaiting_human: 'bg-orange-100 text-orange-700',
  human_active: 'bg-violet-100 text-violet-700', delivered: 'bg-emerald-100 text-emerald-700',
  in_transit: 'bg-blue-100 text-blue-700', shipped: 'bg-blue-100 text-blue-700', processing: 'bg-amber-100 text-amber-700',
  pending: 'bg-amber-100 text-amber-700', cancelled: 'bg-slate-100 text-slate-500',
}

export default function Badge({ value }) {
  return (
    <span className={`inline-block px-2 py-0.5 rounded-full text-xs font-medium ${COLORS[value] || 'bg-slate-100 text-slate-600'}`}>
      {String(value).replace('_', ' ')}
    </span>
  )
}
