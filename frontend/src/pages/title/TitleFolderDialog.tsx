import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorText } from '../../api/client'
import type { TitleFoldersPreview, TitleFolderWay, TitleVersion } from '../../api/types'
import { versionsApi } from '../../api/versions'
import { Dialog } from '../../components/Dialog'
import { Symbol } from '../../components/Symbol'
import { Button, FormMessage } from '../../components/ui'
import { useNotice } from '../../components/useNotice'
import { formatNumber } from '../../lib/format'
import { FolderPicker } from '../files/FolderPicker'
import { folderPath, folderSkipText } from './titleFolderText'

/**
 * "Ordner ändern" fuer eine Fassung (Issue 30): der heutige Ordner, ein anderer ueber die Ordnerauswahl, dann die Frage,
 * ob die Dateien mit umziehen. ⚠️ Kein Textfeld fuer den Pfad (Hausregel). Welcher Weg geht, sagt der Server vorher.
 */
export function TitleFolderDialog({
  titleId,
  version,
  onClose,
  onChanged,
}: {
  titleId: number
  version: TitleVersion & { version_id: number }
  onClose: () => void
  onChanged: () => void
}) {
  const { t, i18n } = useTranslation()
  const notify = useNotice()
  const [picking, setPicking] = useState(false)
  const [preview, setPreview] = useState<TitleFoldersPreview | null>(null)
  const [busy, setBusy] = useState<TitleFolderWay | 'automatic' | null>(null)
  const [problem, setProblem] = useState<unknown>(null)

  const item = preview?.titles[0] ?? null
  const byHand = version.folder_by_hand === true
  // Ohne Dateien, oder wenn sie dort schon liegen, gibt es nichts zu fragen.
  const direct = item !== null && preview !== null && item.move === null && item.place === null && (item.folder === null || item.current === preview.folder)

  async function run(what: TitleFolderWay | 'automatic', done: string) {
    setBusy(what)
    setProblem(null)
    try {
      if (what === 'automatic') await versionsApi.automaticTitleFolders(version.version_id, [titleId])
      else if (preview !== null) {
        const result = await versionsApi.changeTitleFolders(version.version_id, [titleId], preview.folder, what)
        const stayed = result.left[0]
        if (stayed !== undefined) {
          setProblem(folderSkipText(t, stayed.skip))
          setBusy(null)
          return
        }
      }
      notify(done)
      onChanged()
      onClose()
    } catch (error) {
      setProblem(error)
      setBusy(null)
    }
  }

  return (
    <Dialog
      open
      wide
      title={t('title.folder.title', { label: version.label })}
      onClose={() => busy === null && onClose()}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy !== null}>
            {t('common.actions.cancel')}
          </Button>
          {item !== null && direct && (
            <Button onClick={() => void run('place', t('title.folder.done'))} loading={busy === 'place'} disabled={busy !== null}>
              {t('title.folder.take')}
            </Button>
          )}
          {item !== null && !direct && (
            <>
              <Button variant="ghost" onClick={() => void run('place', t('title.folder.done'))} loading={busy === 'place'} disabled={busy !== null || item.place !== null}>
                {t('title.folder.place')}
              </Button>
              <Button onClick={() => void run('move', t('title.folder.done'))} loading={busy === 'move'} disabled={busy !== null || item.move !== null}>
                {t('title.folder.move')}
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <PathLine label={t(byHand ? 'title.folder.nowByHand' : 'title.folder.nowAutomatic')} path={version.location?.path || version.root_folder || t('title.folder.none')} />
        {item !== null && preview !== null && <PathLine label={t('title.folder.new')} path={folderPath(preview.folder, item.folder)} />}
        <div>
          <Button size="sm" variant="ghost" onClick={() => setPicking(true)} disabled={busy !== null}>
            <Symbol name="folder" />
            {t('title.folder.choose')}
          </Button>
        </div>

        {item !== null && direct && <p className="text-sm text-mist-300">{t(item.folder === null ? 'title.folder.noFiles' : 'title.folder.stays')}</p>}
        {item !== null && !direct && (
          <div className="flex flex-col gap-2 text-sm text-mist-400">
            <p className="font-semibold text-mist-100">{t('title.folder.question')}</p>
            <p>
              <span className="font-medium text-mist-200">{t('title.folder.move')}:</span> {t('title.folder.moveHint')}
            </p>
            {item.move !== null && <p className="text-bad-500">{t('title.folder.moveBlocked', { reason: folderSkipText(t, item.move) })}</p>}
            <p>
              <span className="font-medium text-mist-200">{t('title.folder.place')}:</span> {t('title.folder.placeHint')}
            </p>
            {item.place !== null && <p className="text-bad-500">{t('title.folder.placeBlocked', { reason: folderSkipText(t, item.place) })}</p>}
            {item.missing > 0 && <p>{t('title.folder.missing', { count: item.missing, value: formatNumber(item.missing, i18n.language) })}</p>}
          </div>
        )}
        {item !== null && <p className="text-xs text-mist-500">{t('title.folder.future')}</p>}

        {byHand && item === null && (
          <div className="flex flex-col items-start gap-1.5 border-t border-ink-700 pt-4">
            <Button size="sm" variant="ghost" onClick={() => void run('automatic', t('title.folder.automaticDone'))} loading={busy === 'automatic'} disabled={busy !== null}>
              <Symbol name="refresh" />
              {t('title.folder.automatic')}
            </Button>
            <p className="text-xs text-mist-500">{t('title.folder.automaticHint')}</p>
          </div>
        )}
        {problem !== null && <FormMessage>{typeof problem === 'string' ? problem : errorText(t, problem)}</FormMessage>}
      </div>
      {picking && (
        <FolderPicker
          title={t('title.folder.pickerTitle')}
          hint={t('title.folder.pickerHint')}
          start={version.root_folder}
          onClose={() => setPicking(false)}
          onTake={async (path) => {
            // Lehnt der Server den Ordner ab, steht der Grund in der Auswahl.
            setPreview(await versionsApi.previewTitleFolders(version.version_id, [titleId], path))
            setProblem(null)
            setPicking(false)
          }}
        />
      )}
    </Dialog>
  )
}

function PathLine({ label, path }: { label: string; path: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <span className="text-xs text-mist-500">{label}</span>
      <span className="font-mono text-sm break-all text-mist-100">{path}</span>
    </div>
  )
}
