import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { api, type CorrectionIn } from '@/lib/api'

type Props = {
  kind: CorrectionIn['target_kind']
  targetId: string
  /** What is being corrected, for the dialog and the button's accessible name. */
  subject: string
  label?: string
}

/** "Correct this": the founder's words go to the Chief of Staff, who drafts a policy change. */
export function CorrectButton({ kind, targetId, subject, label = 'Correct this' }: Props) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const send = useMutation({
    mutationFn: () => api.createCorrection({ text: text.trim(), target_kind: kind, target_id: targetId }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['corrections'] }),
  })
  const close = () => {
    setOpen(false)
    setText('')
    send.reset()
  }
  return (
    <>
      <Button
        variant="link"
        size="sm"
        className="h-auto px-1 py-0 text-xs text-muted-foreground max-md:min-h-10"
        aria-label={`${label}: ${subject}`}
        onClick={() => setOpen(true)}
      >
        {label}
      </Button>
      <AlertDialog open={open} onOpenChange={(next) => !next && close()}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{send.isSuccess ? 'Correction sent' : 'What should be different?'}</AlertDialogTitle>
            <AlertDialogDescription className="break-words">
              {send.isSuccess ? (
                <>
                  The Chief of Staff is drafting a policy change. It applies as a new version and you get an alert with the diff. See it on the{' '}
                  <Link to="/policies" className="underline underline-offset-4">
                    Policies page
                  </Link>
                  , where you can revert it.
                </>
              ) : (
                <>About: {subject}</>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {!send.isSuccess && (
            <div className="space-y-2">
              <Label htmlFor={`correct-${kind}-${targetId}`}>Your correction</Label>
              <Textarea
                id={`correct-${kind}-${targetId}`}
                maxLength={2000}
                value={text}
                placeholder="e.g. leave quota out of the briefing unless a provider is above 80%"
                onChange={(e) => setText(e.target.value)}
              />
              {send.isError && (
                <p role="alert" className="text-sm text-destructive">
                  {send.error.message}
                </p>
              )}
            </div>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel>{send.isSuccess ? 'Close' : 'Cancel'}</AlertDialogCancel>
            {!send.isSuccess && (
              <Button disabled={send.isPending || !text.trim()} onClick={() => send.mutate()}>
                {send.isPending ? 'Sending…' : 'Send correction'}
              </Button>
            )}
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
