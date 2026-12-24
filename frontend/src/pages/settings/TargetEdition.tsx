import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorText } from '../../api/client'
import { musicApi } from '../../api/music'
import type { TargetSettings, TargetSettingsChange } from '../../api/types'
import { FormMessage, SelectField, Spinner, Switch } from '../../components/ui'
import { formatNumber } from '../../lib/format'

/** So oft fragt die Seite nach, solange der Server die vorhandenen Alben anpasst. */
const POLL_MS = 3000

/**
 * Welche Ausgabe eines Albums das Ziel ist (Standardausgabe oder meiste Titel), und ob ein vollstaendiges Album fertig
 * ist. Gespeichert wird sofort; die vorhandenen Alben zieht der Server im Hintergrund nach.
 */
export function TargetEdition() {
  const { t, i18n } = useTranslation()
  const [state, setState] = useState<TargetSettings | null>(null)
  const [changed, setChanged] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<unknown>(null)

  useEffect(() => {
    const abort = new AbortController()
    musicApi.targetSettings(abort.signal).then(
      (result) => {
        // Eine Antwort ohne Ausgabe (aelterer Server) zeigt den Abschnitt nicht, statt die Seite zu kippen.
        if (!abort.signal.aborted && result?.edition) setState(result)
      },
      (error: unknown) => {
        if (!abort.signal.aborted) setProblem(error)
      },
    )
    return () => abort.abort()
  }, [])

  useEffect(() => {
    if (!state?.applying) return
    const abort = new AbortController()
    const timer = window.setInterval(() => {
      musicApi.targetSettings(abort.signal).then(
        (result) => {
          if (!abort.signal.aborted) setState(result)
        },
        () => undefined,
      )
    }, POLL_MS)
    return () => {
      window.clearInterval(timer)
      abort.abort()
    }
  }, [state?.applying])

  async function change(body: TargetSettingsChange) {
    setBusy(true)
    setProblem(null)
    try {
      setState(await musicApi.changeTargetSettings(body))
      setChanged(true)
    } catch (error) {
      setProblem(error)
    } finally {
      setBusy(false)
    }
  }

  if (state === null) return problem !== null ? <FormMessage>{errorText(t, problem)}</FormMessage> : null
  return (
    <div className="flex flex-col gap-3">
      <SelectField
        label={t('music.versions.edition')}
        hint={t('music.versions.editionHint')}
        value={state.edition}
        onChange={(event) => void change({ edition: event.target.value as TargetSettings['edition'] })}
        disabled={busy}
      >
        <option value="standard">{t('music.versions.editionStandard')}</option>
        <option value="most_tracks">{t('music.versions.editionMost')}</option>
      </SelectField>
      <Switch
        label={t('music.versions.keepOwned')}
        hint={t('music.versions.keepOwnedHint')}
        checked={state.keep_owned}
        onChange={(next) => void change({ keep_owned: next })}
        disabled={busy}
      />
      {state.applying ? (
        <p className="flex items-center gap-2 text-sm text-mist-500" role="status">
          <Spinner />
          {t('music.versions.editionApplying')}
        </p>
      ) : (
        changed &&
        state.last !== null && (
          <p className="text-sm text-ok-500" role="status">
            {t('music.versions.editionDone', { count: state.last.moved, value: formatNumber(state.last.moved, i18n.language) })}
          </p>
        )
      )}
      {problem !== null && <FormMessage>{errorText(t, problem)}</FormMessage>}
    </div>
  )
}
