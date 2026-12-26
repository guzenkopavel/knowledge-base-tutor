import { useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

const labels = { ready: 'Готово', incomplete: 'Не завершено', failed: 'Ошибка', pending: 'В работе' }

export default function IntentReadiness({ preview, account, csrf, refresh }: {
  preview: D['IntentPreview']; account: string; csrf: string; refresh: () => Promise<void>
}) {
  const storage = ['intent-readiness', account, preview.id].join(':')
  const [pending, setPending] = useState<Record<string, string>>(() => {
    try { return JSON.parse(sessionStorage.getItem(storage) || '{}') } catch { return {} }
  })
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  function remember(next: Record<string, string>) {
    sessionStorage.setItem(storage, JSON.stringify(next)); setPending(next)
  }
  async function retry(blockId: string) {
    if (busy || preview.draftVersion == null) return
    const existing = pending[blockId], key = existing || crypto.randomUUID()
    remember({ ...pending, [blockId]: key }); setBusy(true); tell('')
    try {
      const receipt = existing ? await learning('operation', { key })
        : await learning('retryDraft', { id: preview.id }, { blockId },
          { csrf, key, version: preview.draftVersion })
      if (!['confirmed', 'rejected'].includes(receipt.state)) {
        tell('Исход запроса требует сверки. Повторная подготовка заблокирована.')
        return
      }
      const next = { ...pending }; delete next[blockId]; remember(next)
      await refresh()
      tell(receipt.state === 'confirmed' ? 'Запрос блока подтверждён.' : 'Запрос блока отклонён.')
    } catch (error) {
      if (!existing && error instanceof LearningFailure && error.status >= 400 && error.status < 500 && error.status !== 408) {
        const next = { ...pending }; delete next[blockId]; remember(next)
      }
      tell('Проверьте состояние запроса. Повторная подготовка не запущена автоматически.')
    } finally { setBusy(false) }
  }
  if (!preview.readiness) return null
  return <section aria-label="Готовность материалов">
    <h4>Готовность материалов</h4>
    <ul>{preview.readiness.blocks.map(b => <li key={b.id}>
      <strong>{b.title}</strong> · {labels[b.status]} · {b.required ? 'Обязательно' : 'Дополнительно'}
      {b.reason && <p>{b.reason}</p>}
      {(b.retryable || pending[b.id]) && <button type="button" disabled={busy || preview.draftVersion == null}
        onClick={() => void retry(b.id)}>{pending[b.id] ? 'Проверить запрос' : 'Повторить этот блок'}</button>}
    </li>)}</ul>
    <button type="button" disabled={busy} onClick={() => void refresh().catch(() =>
      tell('Не удалось обновить готовность материалов.'))}>Обновить готовность</button>
    {notice && <p role="status">{notice}</p>}
  </section>
}
