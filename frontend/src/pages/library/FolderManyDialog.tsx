import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorText } from '../../api/client'
import type { TitleFolderGroup, TitleFoldersPreview, TitleFoldersResult, TitleFolderWay } from '../../api/types'
import { versionsApi } from '../../api/versions'
import { Dialog } from '../../components/Dialog'
import { Symbol } from '../../components/Symbol'
import { Button, FormMessage, SelectField, Spinner } from '../../components/ui'
import { formatNumber } from '../../lib/format'
import { FolderPicker } from '../files/FolderPicker'
import { folderPath, folderSkipText } from '../title/titleFolderText'

/** Der Umfang: die markierten Titel oder die ganze Ansicht. */
export type FolderScope = { kind: 'movie' | 'series'; ids: number[] | null; state: string | null; q: string | null; tag: string | null }

/** Mehr Zeilen zeigt die Vorschau nicht; wer bleibt, steht zuerst. */
const LINES = 200

/**
 * "Ordner ändern" fuer die Auswahl (Issue 30): ein gemeinsamer bisheriger Ordner, ein neuer, der Weg, die Vorschau je
 * Titel. Der Ordner des Titels und alles darunter behaelt seinen Namen. Wer nicht kann, bleibt und steht mit Grund da.
 */
export function FolderManyDialog({ scope, count, onClose, onDone }: { scope: FolderScope; count: number; onClose: () => void; onDone: (result: TitleFoldersResult) => void }) {
  const { t, i18n } = useTranslation()
  const [asked] = useState(scope)
  const [groups, setGroups] = useState<TitleFolderGroup[] | null>(null)
  const [chosen, setChosen] = useState(0)
  const [preview, setPreview] = useState<TitleFoldersPreview | null>(null)
  // Ab Werk der Weg, der keine Datei anfasst.
  const [way, setWay] = useState<TitleFolderWay>('place')
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<unknown>(null)
  const number = (value: number) => formatNumber(value, i18n.language)

  useEffect(() => {
    let current = true
    versionsApi.titleFolders({ kind: asked.kind, title_ids: asked.ids, state: asked.state, q: asked.q, tag: asked.tag }).then(
      (result) => current && setGroups(result),
      (error: unknown) => current && setProblem(error),
    )
    return () => {
      current = false
    }
  }, [asked])

  const open = (groups ?? []).filter((group) => group.title_ids.length > 0)
  const fed = (groups ?? []).reduce((sum, group) => sum + group.fed, 0)
  const group = open[chosen] ?? null
  const titles = preview?.titles ?? []
  const ready = titles.filter((item) => item[way] === null)
  const lines = [...titles.filter((item) => item[way] !== null), ...ready]

  async function apply() {
    if (group === null || preview === null) return
    setBusy(true)
    setProblem(null)
    try {
      const result = await versionsApi.changeTitleFolders(group.version_id, ready.map((item) => item.title_id), preview.folder, way)
      const stayed = titles.filter((item) => item[way] !== null).map((item) => ({ title_id: item.title_id, skip: item[way] as string }))
      onDone({ changed: result.changed, left: [...stayed, ...result.left] })
    } catch (error) {
      setProblem(error)
      setBusy(false)
    }
  }

  return (
    <Dialog
      open
      wide
      title={t('library.select.folder.title', { count, value: number(count) })}
      onClose={() => !busy && onClose()}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.actions.cancel')}
          </Button>
          <Button onClick={() => void apply()} loading={busy} disabled={ready.length === 0}>
            {t('library.select.folder.apply', { count: ready.length, value: number(ready.length) })}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {groups === null && problem === null && (
          <p className="flex items-center gap-2 text-sm text-mist-500" role="status">
            <Spinner />
            {t('common.loading')}
          </p>
        )}
        {groups !== null && open.length === 0 && <p className="text-sm text-mist-300">{t('library.select.folder.nothing')}</p>}
        {group !== null && (
          <>
            <SelectField
              label={t('library.select.folder.from')}
              value={chosen}
              disabled={busy}
              onChange={(event) => {
                setChosen(Number(event.target.value))
                setPreview(null)
              }}
            >
              {open.map((item, index) => (
                <option key={`${item.version_id}-${item.folder ?? ''}`} value={index}>
                  {t('library.select.folder.fromOption', {
                    label: item.label,
                    folder: item.folder ?? t('title.folder.none'),
                    count: item.title_ids.length,
                    value: number(item.title_ids.length),
                    interpolation: { escapeValue: false },
                  })}
                </option>
              ))}
            </SelectField>
            <div className="flex min-w-0 flex-col items-start gap-1.5">
              <span className="text-sm font-medium text-mist-300">{t('library.select.folder.to')}</span>
              {preview !== null && <span className="font-mono text-sm break-all text-mist-100">{preview.folder}</span>}
              <Button size="sm" variant="ghost" onClick={() => setPicking(true)} disabled={busy}>
                <Symbol name="folder" />
                {t(preview === null ? 'library.select.folder.choose' : 'title.folder.choose')}
              </Button>
            </div>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1.5 text-sm font-medium text-mist-300">{t('title.folder.question')}</legend>
              <WayChoice checked={way === 'place'} disabled={busy} label={t('title.folder.place')} hint={t('title.folder.placeHint')} onChoose={() => setWay('place')} />
              <WayChoice checked={way === 'move'} disabled={busy} label={t('title.folder.move')} hint={t('title.folder.moveHint')} onChoose={() => setWay('move')} />
            </fieldset>
          </>
        )}
        {fed > 0 && <p className="text-xs text-mist-500">{t('library.select.folder.fed', { count: fed, value: number(fed) })}</p>}
        {preview !== null && (
          <div className="flex flex-col gap-2 border-t border-ink-700 pt-4">
            <p className="text-sm font-semibold text-mist-100" aria-live="polite">
              {t('library.select.folder.preview', { ready: number(ready.length), left: number(titles.length - ready.length) })}
            </p>
            <ul aria-label={t('library.select.folder.list')} className="flex max-h-80 flex-col gap-2 overflow-y-auto">
              {lines.slice(0, LINES).map((item) => {
                const skip = item[way]
                return (
                  <li key={item.title_id} className="flex min-w-0 flex-col text-sm">
                    <span className="text-mist-100">{item.year ? `${item.name} (${item.year})` : item.name}</span>
                    <span className="font-mono text-xs break-all text-mist-500">
                      {t('library.select.folder.line', {
                        from: item.current === null ? t('title.folder.none') : folderPath(item.current, item.folder),
                        to: folderPath(preview.folder, item.folder),
                        interpolation: { escapeValue: false },
                      })}
                    </span>
                    {skip !== null && <span className="text-xs text-bad-500">{t('library.select.folder.stays', { reason: folderSkipText(t, skip) })}</span>}
                    {skip === null && item.missing > 0 && way === 'place' && (
                      <span className="text-xs text-mist-400">{t('title.folder.missing', { count: item.missing, value: number(item.missing) })}</span>
                    )}
                  </li>
                )
              })}
            </ul>
            {lines.length > LINES && <p className="text-xs text-mist-500">{t('library.select.folder.more', { count: lines.length - LINES, value: number(lines.length - LINES) })}</p>}
            <p className="text-xs text-mist-500">{t('title.folder.future')}</p>
          </div>
        )}
        {problem !== null && <FormMessage>{errorText(t, problem)}</FormMessage>}
      </div>
      {picking && group !== null && (
        <FolderPicker
          title={t('title.folder.pickerTitle')}
          hint={t('title.folder.pickerHint')}
          start={group.folder}
          onClose={() => setPicking(false)}
          onTake={async (path) => {
            setPreview(await versionsApi.previewTitleFolders(group.version_id, group.title_ids, path))
            setPicking(false)
          }}
        />
      )}
    </Dialog>
  )
}

function WayChoice({ checked, disabled, label, hint, onChoose }: { checked: boolean; disabled: boolean; label: string; hint: string; onChoose: () => void }) {
  return (
    <label className={'flex cursor-pointer items-start gap-3 rounded-xl border px-3.5 py-2.5 ' + (checked ? 'border-accent-500/60 bg-accent-500/10' : 'border-ink-700 bg-ink-900')}>
      <input type="radio" name="folder-way" className="mt-1 h-4 w-4 shrink-0 accent-accent-500" checked={checked} disabled={disabled} onChange={onChoose} />
      <span className="flex min-w-0 flex-col">
        <span className="text-sm text-mist-100">{label}</span>
        <span className="text-xs text-mist-500">{hint}</span>
      </span>
    </label>
  )
}
