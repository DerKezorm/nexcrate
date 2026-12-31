import type { TFunction } from 'i18next'

/** Warum ein Titel seinen Ordner behaelt (Issue 30). Die Codes kommen vom Server, unbekannte bekommen den allgemeinen Satz. */
export function folderSkipText(t: TFunction, skip: string): string {
  switch (skip) {
    case 'folder_missing':
      return t('title.folder.skip.folder_missing')
    case 'other_disk':
      return t('title.folder.skip.other_disk')
    case 'shared_folder':
      return t('title.folder.skip.shared_folder')
    case 'target_exists':
      return t('title.folder.skip.target_exists')
    case 'busy':
      return t('title.folder.skip.busy')
    case 'fed':
      return t('title.folder.skip.fed')
    case 'title_folder':
      return t('title.folder.skip.title_folder')
    case 'not_there':
      return t('title.folder.skip.not_there')
    case 'incomplete':
      return t('title.folder.skip.incomplete')
    case 'taken':
      return t('title.folder.skip.taken')
    case 'gone':
      return t('title.folder.skip.gone')
    default:
      return t('title.folder.skip.move_failed')
  }
}

/** Der Ordner des Titels unter seinem Ordner, mit dem Trennzeichen des Pfads. Ohne Dateien steht der Ordner allein. */
export function folderPath(root: string, folder: string | null): string {
  if (folder === null) return root
  const separator = root.includes('\\') && !root.includes('/') ? '\\' : '/'
  return root.replace(/[/\\]+$/, '') + separator + folder
}
