import { Check, ShieldAlert, Terminal, X } from 'lucide-react'
import type { PendingApproval } from '../types'

interface ApprovalCardProps {
  approval: PendingApproval
  onDecide: (approvalId: string, approved: boolean) => void
}

export function DiffText({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <pre className="max-h-72 overflow-auto rounded-lg border border-white/8 bg-[#080a10] p-3 font-mono text-[11.5px] leading-relaxed">
      {lines.map((line, i) => {
        let cls = 'text-slate-300'
        if (line.startsWith('+') && !line.startsWith('+++')) {
          cls = 'bg-emerald-500/12 text-emerald-300'
        } else if (line.startsWith('-') && !line.startsWith('---')) {
          cls = 'bg-rose-500/12 text-rose-300'
        } else if (line.startsWith('@@')) {
          cls = 'text-indigo-300'
        } else if (line.startsWith('PS>')) {
          cls = 'text-amber-300 font-semibold'
        }
        return (
          <div key={i} className={`whitespace-pre-wrap px-1 ${cls}`}>
            {line || ' '}
          </div>
        )
      })}
    </pre>
  )
}

export function ApprovalCard({ approval, onDecide }: ApprovalCardProps) {
  const isShell = approval.tool_name === 'run_powershell'

  return (
    <div className="my-3 rounded-xl border border-amber-400/35 bg-amber-500/8 p-3.5 shadow-lg shadow-black/20">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-amber-200">
          {isShell ? (
            <Terminal className="h-4 w-4 text-amber-300" />
          ) : (
            <ShieldAlert className="h-4 w-4 text-amber-300" />
          )}
          <span>Approval Required · {approval.tool_name}</span>
        </div>
        <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-medium text-amber-200">
          Waiting for you
        </span>
      </div>

      {typeof approval.arguments.path === 'string' && (
        <div className="mb-2 font-mono text-[11px] text-slate-300">
          Target: {approval.arguments.path}
        </div>
      )}

      <DiffText text={approval.preview || JSON.stringify(approval.arguments, null, 2)} />

      <div className="mt-3 flex items-center justify-end gap-2">
        <button
          disabled={approval.resolving}
          onClick={() => onDecide(approval.approval_id, false)}
          className="flex items-center gap-1.5 rounded-lg border border-rose-400/30 bg-rose-500/12 px-3 py-1.5 text-xs font-medium text-rose-200 transition hover:bg-rose-500/20 disabled:opacity-50"
        >
          <X className="h-3.5 w-3.5" />
          Deny
        </button>
        <button
          disabled={approval.resolving}
          onClick={() => onDecide(approval.approval_id, true)}
          className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
        >
          <Check className="h-3.5 w-3.5" />
          Approve & Run
        </button>
      </div>
    </div>
  )
}
