import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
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
  const hasFile = Boolean(citation?.file_id)
  const [pdfDoc, setPdfDoc] = useState(null)
  const [numPages, setNumPages] = useState(0)
  const [currentPage, setCurrentPage] = useState(citation?.page || 1)
  const [loadingPdf, setLoadingPdf] = useState(hasFile)
  const [error, setError] = useState(hasFile ? '' : 'Original PDF page unavailable for this unverified citation.')
  const [highlightBoxes, setHighlightBoxes] = useState([])
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 })

  const canvasRef = useRef(null)
  const scrollAreaRef = useRef(null)

  const handleClose = (e) => {
    if (e) {
      e.preventDefault()
      e.stopPropagation()
    }
    onClose()
  }

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  useEffect(() => {
    if (!hasFile) return
    let cancelled = false
    let loadedDoc = null
    let loadingTask = null

    const loadPdf = async () => {
      setLoadingPdf(true)
      setError('')
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}/files/${citation.file_id}/pdf`)
        if (!res.ok) {
          throw new Error('Could not load PDF document.')
        }
        const buffer = await res.arrayBuffer()
        loadingTask = pdfjsLib.getDocument({ data: buffer })
        loadedDoc = await loadingTask.promise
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
      try {
        if (typeof loadedDoc?.destroy === 'function') {
          Promise.resolve(loadedDoc.destroy()).catch(() => {})
        } else if (typeof loadingTask?.destroy === 'function') {
          Promise.resolve(loadingTask.destroy()).catch(() => {})
        } else if (typeof loadedDoc?.cleanup === 'function') {
          loadedDoc.cleanup()
        }
      } catch {
        // Ignore pdf.js teardown errors on unmount
      }
    }
  }, [chatId, citation?.file_id, citation?.page, hasFile])

  useEffect(() => {
    if (!pdfDoc || !currentPage) return
    let cancelled = false

    const renderPageAndHighlights = async () => {
      try {
        const page = await pdfDoc.getPage(currentPage)
        if (cancelled) return

        const baseViewport = page.getViewport({ scale: 1 })
        const targetWidth = Math.min(520, window.innerWidth - 56)
        const scale = Math.max(0.65, targetWidth / baseViewport.width)
        const viewport = page.getViewport({ scale })

        const canvas = canvasRef.current
        if (!canvas) return
        const ctx = canvas.getContext('2d')
        const dpr = window.devicePixelRatio || 1
        const cssWidth = Math.floor(viewport.width)
        const cssHeight = Math.floor(viewport.height)
        canvas.width = Math.floor(viewport.width * dpr)
        canvas.height = Math.floor(viewport.height * dpr)
        canvas.style.width = `${cssWidth}px`
        canvas.style.height = `${cssHeight}px`
        setCanvasSize({ width: cssWidth, height: cssHeight })

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
        await page.render({ canvasContext: ctx, viewport }).promise

        if (cancelled) return
        if (currentPage === (citation?.page || 1) && citation?.quote) {
          const pageRes = await authFetch(
            `${API_BASE}/chats/${chatId}/files/${citation.file_id}/pages/${currentPage}`
          )
          if (pageRes.ok && !cancelled) {
            const pageData = await pageRes.json()
            const boxes = findQuoteBoxes(pageData.words, citation.quote)
            setHighlightBoxes(boxes)
            if (boxes.length > 0 && scrollAreaRef.current) {
              const targetY = Math.max(0, boxes[0].y0 * cssHeight - 48)
              scrollAreaRef.current.scrollTo({ top: targetY, behavior: 'smooth' })
            }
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

  return createPortal(
    <div
      className="fixed inset-0 z-[9999] bg-black/70 backdrop-blur-xs flex items-center justify-center p-3 sm:p-4"
      onClick={handleClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="bg-[#12151B] border border-[#262B36] rounded-2xl w-full max-w-xl max-h-[78dvh] flex flex-col overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-2.5 px-4 py-3.5 border-b border-[#262B36] shrink-0">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-xs sm:text-sm font-semibold text-white truncate max-w-[190px] sm:max-w-[320px]">
                {citation.file || 'Document'}
              </h3>
              <span className="text-[11px] text-gray-400">
                p.{currentPage}{numPages ? ` / ${numPages}` : ''}
              </span>
              <span
                className={`text-[10px] font-medium px-1.5 py-0.5 rounded-full border ${
                  citation.verified
                    ? 'text-emerald-300 bg-emerald-500/10 border-emerald-500/30'
                    : 'text-amber-300 bg-amber-500/10 border-amber-500/30'
                }`}
              >
                {citation.verified ? 'Verified' : 'Unverified'}
              </span>
            </div>
            {citation.quote && (
              <div className="mt-1.5 max-h-14 overflow-y-auto text-[11px] leading-relaxed text-gray-300 bg-[#171A21] border border-[#262B36] rounded-lg px-2.5 py-1.5">
                &ldquo;{citation.quote}&rdquo;
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={handleClose}
            className="w-7 h-7 flex items-center justify-center text-gray-400 hover:text-white bg-[#171A21] hover:bg-[#222733] border border-[#2A2E38] rounded-lg cursor-pointer shrink-0 transition-colors"
            aria-label="Close PDF viewer"
            title="Close (Esc)"
          >
            <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>

        <div ref={scrollAreaRef} className="flex-1 overflow-auto p-3 flex flex-col items-center bg-[#0B0D11]">
          {loadingPdf && (
            <p className="text-xs text-gray-400 py-10">Loading PDF page...</p>
          )}
          {error && (
            <p className="text-xs text-red-400 py-10 text-center">{error}</p>
          )}
          {!loadingPdf && !error && (
            <div
              className="relative shadow-lg border border-[#262B36] bg-white shrink-0"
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
          <div className="flex items-center justify-center gap-3 px-3 py-2 border-t border-[#262B36] bg-[#12151B] shrink-0">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              className="text-[11px] px-2.5 py-1 rounded-md border border-[#2A2E38] text-gray-300 hover:text-white disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            >
              Prev
            </button>
            <span className="text-[11px] text-gray-400">
              {currentPage} / {numPages}
            </span>
            <button
              type="button"
              disabled={currentPage >= numPages}
              onClick={() => setCurrentPage((p) => Math.min(numPages, p + 1))}
              className="text-[11px] px-2.5 py-1 rounded-md border border-[#2A2E38] text-gray-300 hover:text-white disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>,
    document.body
  )
}

export default PdfCitationModal
