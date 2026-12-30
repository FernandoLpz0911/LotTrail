import { useEffect, useState } from 'react'
import { Button, InlineNotification } from '@carbon/react'
import QuestionCard from '../parts/QuestionCard.jsx'
import { api } from '../api.js'

const SHOWN = { lot: 'Lot number', part: 'Part number', quantity: 'Quantity', time: 'Time', machine: 'Machine',
  operator: 'Operator', shift: 'Shift', step: 'Process step', alarm: 'Machine stop', extra: 'Extra detail' }

// params: { fileId, result } where result is the FileResult from the upload.
// With only a fileId, for a file saved earlier or opened in another browser, the server has the questions.
export default function Check({ go, params }) {
  const { fileId } = params || {}
  const kept = params?.result || (fileId ? api.uploadResult(fileId) : null)
  const [loaded, setLoaded] = useState(null)
  const [problem, setProblem] = useState(null)
  const missing = !kept && fileId
  useEffect(() => {
    if (missing) api.fileQuestions(fileId).then(setLoaded).catch(setProblem)
  }, [missing, fileId])
  const result = kept || loaded
  const back = <button type="button" className="link-btn" onClick={() => go('files')}>Back to files</button>

  if (problem) return <p role="alert">{problem.message} {problem.fix} {back}</p>
  if (!result) return missing ? <p role="status">Getting the questions...</p> : <p>Nothing to check. {back}</p>
  return <Questions key={result.file_id} go={go} result={result} />
}

function Questions({ go, result }) {
  const [answers, setAnswers] = useState(() =>
    Object.fromEntries((result?.questions || []).map((q) => [q.question_id, q.preselected])))
  const again = result.status === 'ready'
  const [showMatched, setShowMatched] = useState(again)
  const [moved, setMoved] = useState({})
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)

  const { questions, matched, source_file: name, fell_back } = result
  const ready = questions.every((q) => answers[q.question_id])

  async function save(e) {
    e.preventDefault()
    if (!ready || saving) return
    setSaving(true)
    setError(null)
    try {
      await api.sendAnswers(result.file_id, questions.map((q) => ({ question_id: q.question_id, value: answers[q.question_id] })),
        Object.entries(moved).map(([position, field]) => ({ position: Number(position), field })))
      go('files', { saved: name })
    } catch (err) {
      setError(err)
      setSaving(false)
    }
  }

  return (
    <form onSubmit={save} style={{ maxWidth: 800, margin: '0 auto' }}>
      <h1>{again ? 'Change your answers' : `${questions.length} ${questions.length === 1 ? 'thing' : 'things'} to check`}</h1>
      <p>{again ? `${name}. Saving reads the file again with the new answers.` : `${name}. Everything else was matched.`}</p>
      {fell_back && (
        <InlineNotification kind="warning" lowContrast hideCloseButton title="Granite's answer could not be read."
          subtitle="Every column is a question, with no guess. Nothing was merged." />
      )}
      {questions.map((q) => (
        <QuestionCard key={q.question_id} question={q} value={answers[q.question_id]}
          onChange={(v) => setAnswers({ ...answers, [q.question_id]: v })} />
      ))}
      {error && <p role="alert">{error.message} {error.fix}</p>}
      <div style={{ display: 'flex', gap: '1.5rem', alignItems: 'center' }}>
        <Button type="submit" kind="primary" disabled={!ready || saving}>Save these answers</Button>
        <button type="button" className="link-btn" onClick={() => go('files')}>Back to files</button>
        <button type="button" className="link-btn" style={{ marginLeft: 'auto' }} aria-expanded={showMatched}
          onClick={() => setShowMatched(!showMatched)}>
          See the {matched.length} matched columns
        </button>
      </div>
      {showMatched && (
        <ul aria-label="Matched columns" className="matched-columns">
          {matched.map((m) => (
            <li key={m.position}>
              <label htmlFor={`column-${m.position}`}>{m.header}</label>
              <select id={`column-${m.position}`} value={moved[m.position] ?? m.field}
                onChange={(e) => setMoved({ ...moved, [m.position]: e.target.value })}>
                {Object.entries(SHOWN).map(([field, text]) => <option key={field} value={field}>{text}</option>)}
              </select>
            </li>
          ))}
        </ul>
      )}
    </form>
  )
}
