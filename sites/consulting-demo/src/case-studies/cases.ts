/** Invented examples (BRIEF.md). They name no client and state no results. */
export interface CaseStudy {
  title: string
  industry: string
  capability: string
  situation: string
  approach: string
  deliverable: string
}

export const CASES: readonly CaseStudy[] = [
  {
    title: 'Board bring-up',
    industry: 'Electronics hardware',
    capability: 'Dashboards',
    situation: 'Bring-up results are spread across spreadsheets.',
    approach: 'One import step brings the results into one place.',
    deliverable: 'A pass/fail view for each board.',
  },
  {
    title: 'Weekly status',
    industry: 'Robotics',
    capability: 'Report drafting',
    situation: 'The weekly status report is assembled by hand.',
    approach: 'A draft is generated, and an engineer checks it before it is shared.',
    deliverable: 'A report draft ready for review.',
  },
]
