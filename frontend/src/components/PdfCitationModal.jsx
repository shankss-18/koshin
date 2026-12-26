import { useEffect, useRef, useState } from 'react'
import * as pdfjsLib from 'pdfjs-dist'
import workerSrc from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import API_BASE from '../config'
import authFetch from '../authFetch'

pdfjsLib.GlobalWorkerOptions.workerSrc = workerSrc

const normalizeToken = (val) =>
  String(val || '')
    .toLowerCase()
    .replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, '')

const findQuoteBoxes = (words, quote) => {
  if (!Array.isArray(words) || words.length === 0 || !quote) return []

  const quoteTokens = quote
    .split(/\s+/)
    .map(normalizeToken)
    .filter(Boolean)
  if (quoteTokens.length === 0) return []

  const normWords = words.map((w) => normalizeToken(w.text))

  // Exact contiguous token match first
  for (let start = 0; start <= normWords.length - quoteTokens.length; start += 1) {
    let matched = true
    for (let offset = 0; offset < quoteTokens.length; offset += 1) {
      if (normWords[start + offset] !== quoteTokens[offset]) {
        matched = false
        break
      }
    }
    if (matched) {
      return words.slice(start, start + quoteTokens.length)
    }
  }

  // Fallback: best sliding window covering >= 60% of quote tokens
  const qSet = new Set(quoteTokens)
  const windowSize = Math.min(normWords.length, Math.max(quoteTokens.length + 3, quoteTokens.length))
  let bestScore = 0
  let bestSlice = []
  for (let start = 0; start <= normWords.length - Math.min(windowSize, normWords.length); start += 1) {
    const slice = normWords.slice(start, start + windowSize)
    const hits = slice.filter((t) => t && qSet.has(t)).length
    if (hits > bestScore) {
      bestScore = hits
      bestSlice = words.slice(start, start + windowSize).filter((w) => qSet.has(normalizeToken(w.text)))
    }
  }
  if (bestScore >= Math.max(2, Math.ceil(quoteTokens.length * 0.6))) {
    return bestSlice
  }
  return []
}

const PdfCitationModal = ({ chatId, citation, onClose }) => {
  const [pdfDoc, setPdfDoc] = useState(null)
  const [numPages, setNumPages] = useState(0)
  const [currentPage, setCurrentPage] = useState(citation?.page || 1)
  const [loadingPdf, setLoadingPdf] = useState(true)
  const [error, setError] = useState('')
  const [highlightBoxes, setHighlightBoxes] = useState([])
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 })

  const canvasRef = useRef(null)

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  useEffect(() => {
    if (!citation?.file_id) return
    let cancelled = false
    let loadedDoc = null

    const loadPdf = async () => {
      setLoadingPdf(true)
      setError('')
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}/files/${citation.file_id}/pdf`)
        if (!res.ok) {
          throw new Error('Could not load PDF document.')
        }
        const buffer = await res.arrayBuffer()
        const task = pdfjsLib.getDocument({ data: buffer })
        loadedDoc = await task.promise
        if (!cancelled) {
          setPdfDoc(loadedDoc)
          setNumPages(loadedDoc.numPages)
          setCurrentPage(Math.min(Math.max(1, citation.page || 1), loadedDoc.numPages))
        }
      } catch (err) {
        if (!cancelled) {
          setError(err?.message || 'Failed to render PDF.')
        }
      } finally {
        if (!cancelled) {
          setLoadingPdf(false)
        }
      }
    }

    loadPdf()
    return () => {
      cancelled = true
      if (loadedDoc) {
        loadedDoc.destroy().catch(() => {})
      }
    }
  }, [chatId, citation?.file_id, citation?.page])

  useEffect(() => {
    if (!pdfDoc || !currentPage) return
    let cancelled = false

    const renderPageAndHighlights = async () => {
      try {
        const page = await pdfDoc.getPage(currentPage)
        if (cancelled) return

        const baseViewport = page.getViewport({ scale: 1 })
        const targetWidth = Math.min(760, window.innerWidth - 64)
        const scale = Math.max(0.8, targetWidth / baseViewport.width)
        const viewport = page.getViewport({ scale })

        const canvas = canvasRef.current
        if (!canvas) return
        const ctx = canvas.getContext('2d')
        const dpr = window.devicePixelRatio || 1
        canvas.width = Math.floor(viewport.width * dpr)
        canvas.height = Math.floor(viewport.height * dpr)
        canvas.style.width = `${Math.floor(viewport.width)}px`
        canvas.style.height = `${Math.floor(viewport.height)}px`
        setCanvasSize({ width: Math.floor(viewport.width), height: Math.floor(viewport.height) })

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
        await page.render({ canvasContext: ctx, viewport }).promise

        if (cancelled) return
        if (currentPage === (citation?.page || 1) && citation?.quote) {
          const pageRes = await authFetch(
            `${API_BASE}/chats/${chatId}/files/${citation.file_id}/pages/${currentPage}`
          )
          if (pageRes.ok && !cancelled) {
            const pageData = await pageRes.json()
            setHighlightBoxes(findQuoteBoxes(pageData.words, citation.quote))
          }
        } else {
          setHighlightBoxes([])
        }
      } catch (err) {
        console.log(err)
      }
    }

    renderPageAndHighlights()
    return () => {
      cancelled = true
    }
  }, [pdfDoc, currentPage, chatId, citation?.file_id, citation?.page, citation?.quote])

  if (!citation) return null

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="bg-[#12151B] border border-[#262B36] rounded-2xl w-full max-w-4xl max-h-[92dvh] flex flex-col overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 px-5 py-3.5 border-b border-[#262B36]">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-sm font-semibold text-white truncate">
                {citation.file || 'Document'}
              </h3>
              <span className="text-xs text-gray-400">
                Page {currentPage}{numPages ? ` of ${numPages}` : ''}
              </span>
              <span
                className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                  citation.verified
                    ? 'text-emerald-300 bg-emerald-500/10 border-emerald-500/30'
                    : 'text-amber-300 bg-amber-500/10 border-amber-500/30'
                }`}
              >
                {citation.verified ? 'Verified' : 'Unverified'}
              </span>
            </div>
            {citation.quote && (
              <p className="mt-1.5 text-xs text-gray-300 bg-[#171A21] border border-[#262B36] rounded-lg px-2.5 py-1.5 line-clamp-2">
                &ldquo;{citation.quote}&rdquo;
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-gray-400 hover:text-white px-2 py-1 rounded-lg hover:bg-white/5 cursor-pointer shrink-0"
            aria-label="Close PDF viewer"
          >
            ✕
          </button>
        </div>

        <div className="flex-1 overflow-auto p-4 flex flex-col items-center bg-[#0B0D11]">
          {loadingPdf && (
            <p className="text-sm text-gray-400 py-12">Loading PDF page...</p>
          )}
          {error && (
            <p className="text-sm text-red-400 py-12">{error}</p>
          )}
          {!loadingPdf && !error && (
            <div
              className="relative shadow-lg border border-[#262B36] bg-white"
              style={{
                width: canvasSize.width || 'auto',
                height: canvasSize.height || 'auto',
              }}
            >
              <canvas ref={canvasRef} className="block" />
              {highlightBoxes.map((box, idx) => (
                <div
                  key={idx}
                  className="absolute pointer-events-none rounded-[2px] bg-[#d98c4a]/40 border border-[#d98c4a]"
                  style={{
                    left: `${box.x0 * 100}%`,
                    top: `${box.y0 * 100}%`,
                    width: `${Math.max(0.005, box.x1 - box.x0) * 100}%`,
                    height: `${Math.max(0.005, box.y1 - box.y0) * 100}%`,
                  }}
                />
              ))}
            </div>
          )}
        </div>

        {numPages > 1 && (
          <div className="flex items-center justify-center gap-3 px-4 py-2.5 border-t border-[#262B36] bg-[#12151B]">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              className="text-xs px-3 py-1.5 rounded-lg border border-[#2A2E38] text-gray-300 hover:text-white disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            >
              Previous
            </button>
            <span className="text-xs text-gray-400">
              {currentPage} / {numPages}
            </span>
            <button
              type="button"
              disabled={currentPage >= numPages}
              onClick={() => setCurrentPage((p) => Math.min(numPages, p + 1))}
              className="text-xs px-3 py-1.5 rounded-lg border border-[#2A2E38] text-gray-300 hover:text-white disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

export default PdfCitationModal
