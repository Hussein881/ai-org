import { useState } from 'react'

import { SelectField } from '@/components/SelectField'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { CASES, type CaseStudy } from '@/case-studies/cases'

const ALL_INDUSTRIES = 'All industries'
const ALL_CAPABILITIES = 'All capabilities'
const LABEL = 'Illustrative example'

const unique = (values: string[]) => [...new Set(values)]

function CaseCard({ study }: { study: CaseStudy }) {
  return (
    <li className="flex flex-col items-start gap-2 rounded-lg border border-border p-4">
      <p className="font-mono text-xs text-muted-foreground">{LABEL}</p>
      <h3 className="font-semibold">{study.title}</h3>
      <p className="text-sm text-muted-foreground">
        {study.industry} · {study.capability}
      </p>
      <p className="text-sm">{study.situation}</p>
      <Dialog>
        <DialogTrigger render={<Button variant="outline" className="mt-auto" />}>
          Details<span className="sr-only">: {study.title}</span>
        </DialogTrigger>
        <DialogContent>
          <p className="font-mono text-xs text-muted-foreground">{LABEL}</p>
          <DialogTitle className="mt-1 text-lead font-semibold">{study.title}</DialogTitle>
          <DialogDescription className="mt-1 text-sm text-muted-foreground">
            Not a real client engagement. It shows how the work would go.
          </DialogDescription>
          <dl className="mt-3 text-sm">
            {(
              [
                ['Situation', study.situation],
                ['Approach', study.approach],
                ['Deliverable', study.deliverable],
              ] as const
            ).map(([term, text]) => (
              <div key={term} className="mt-2">
                <dt className="font-medium">{term}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
          <DialogClose render={<Button className="mt-4" />}>Close</DialogClose>
        </DialogContent>
      </Dialog>
    </li>
  )
}

export function CaseStudies() {
  const [industry, setIndustry] = useState(ALL_INDUSTRIES)
  const [capability, setCapability] = useState(ALL_CAPABILITIES)
  const shown = CASES.filter(
    (study) =>
      (industry === ALL_INDUSTRIES || study.industry === industry) &&
      (capability === ALL_CAPABILITIES || study.capability === capability),
  )

  return (
    <div className="mt-4">
      <div className="flex flex-wrap gap-3">
        <SelectField
          label="Industry"
          value={industry}
          options={[ALL_INDUSTRIES, ...unique(CASES.map((study) => study.industry))]}
          onChange={setIndustry}
        />
        <SelectField
          label="Capability"
          value={capability}
          options={[ALL_CAPABILITIES, ...unique(CASES.map((study) => study.capability))]}
          onChange={setCapability}
        />
      </div>
      <p role="status" className="mt-3 text-sm text-muted-foreground">
        Showing {shown.length} of {CASES.length} examples
      </p>
      {shown.length === 0 ? (
        <div className="mt-3 rounded-lg bg-muted p-4 text-sm">
          <p>No examples match this industry and capability.</p>
          <Button
            variant="outline"
            className="mt-2"
            onClick={() => {
              setIndustry(ALL_INDUSTRIES)
              setCapability(ALL_CAPABILITIES)
            }}
          >
            Clear filters
          </Button>
        </div>
      ) : (
        <ul className="mt-3 grid gap-4 md:grid-cols-2">
          {shown.map((study) => (
            <CaseCard key={study.title} study={study} />
          ))}
        </ul>
      )}
    </div>
  )
}
