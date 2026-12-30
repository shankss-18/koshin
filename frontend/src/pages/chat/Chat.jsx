import { useEffect, useRef, useState } from 'react'
import './chat.css'
import docImage from './icons/doc-icon.png'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useNavigate, useParams } from 'react-router-dom'
import API_BASE from '../../config'
import authFetch from '../../authFetch'
import PdfCitationModal from '../../components/PdfCitationModal'

const STARTER_PROMPTS = [
  'Summarize the key points from these documents',
  'What are the main takeaways or findings?',
  'List all important skills, terms, or metrics mentioned',
]

const sanitizeMarkdown = (text) => {
  if (!text) return ''
  // Remove leading horizontal rules and convert stray HTML <br> tags into clean Markdown
  const withoutLeadingHr = text.trim().replace(/^\s*(?:---|\*\*\*)\s*\n+/, '')
  return withoutLeadingHr
    .split('\n')
    .map((line) => {
      if (line.trimStart().startsWith('|')) {
        return line.replace(/<br\s*\/?>/gi, '; ')
      }
      return line.replace(/<br\s*\/?>/gi, '\n')
    })
    .join('\n')
}

const linkifyCitations = (text, sources) => {
  if (!text || !Array.isArray(sources) || sources.length === 0) return text
  const validNums = new Set(sources.map((s) => s.citation_num).filter(Boolean))
  return text.replace(/\[(\d+)\](?!\()/g, (full, numStr) => {
    const num = Number(numStr)
    if (validNums.has(num)) {
      return `[${num}](#citation-${num})`
    }
    return full
  })
}

const createMarkdownComponents = (sources, onCitationClick) => ({
  table: ({ children }) => (
    <div className="my-4 w-full overflow-x-auto rounded-xl border border-[#262B36] bg-[#12151B]">
      <table className="w-full border-collapse text-left text-[12px] sm:text-[13px]">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="bg-[#171A21] border-b border-[#262B36] text-gray-200">
      {children}
    </thead>
  ),
  tbody: ({ children }) => (
    <tbody className="divide-y divide-[#1E222B] text-gray-300">
      {children}
    </tbody>
  ),
  tr: ({ children }) => (
    <tr className="hover:bg-[#171A21]/60 transition-colors">
      {children}
    </tr>
  ),
  th: ({ children }) => (
    <th className="px-3.5 py-2.5 font-semibold text-gray-100 whitespace-nowrap">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="px-3.5 py-2.5 align-top leading-relaxed">
      {children}
    </td>
  ),
  a: ({ href, children }) => {
    if (href && href.startsWith('#citation-')) {
      const citNum = Number(href.replace('#citation-', ''))
      const matched = (sources || []).find((s) => s.citation_num === citNum)
      return (
        <button
          type="button"
          onClick={() => matched && onCitationClick(matched)}
          title={matched ? `${matched.file || 'Unknown'} p.${matched.page || '?'} (${matched.verified ? 'Verified' : 'Unverified'})` : 'Citation'}
          className={`inline-flex items-center justify-center mx-1 px-1.5 py-0.5 rounded text-[11px] font-semibold align-baseline border transition-colors ${
            matched?.verified
              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35 hover:bg-emerald-500/25 cursor-pointer'
              : 'bg-amber-500/15 text-amber-300 border-amber-500/35 hover:bg-amber-500/25 cursor-pointer'
          }`}
        >
          [{citNum}]
        </button>
      )
    }
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-[#d98c4a] underline decoration-[#d98c4a]/50 hover:decoration-[#d98c4a] transition-colors"
      >
        {children}
      </a>
    )
  },
  blockquote: ({ children }) => (
    <blockquote className="my-3 border-l-2 border-[#d98c4a] bg-[#14171F] pl-3.5 pr-3 py-2 rounded-r-lg text-gray-300">
      {children}
    </blockquote>
  ),
  pre: ({ children }) => (
    <pre className="my-3 overflow-x-auto rounded-xl border border-[#262B36] bg-[#12151B] p-3.5 text-xs leading-relaxed text-gray-200">
      {children}
    </pre>
  ),
  code: ({ className, children, ...props }) => {
    const isBlock = Boolean(className)
    if (isBlock) {
      return <code className={className} {...props}>{children}</code>
    }
    return (
      <code className="rounded-md bg-[#1B1F29] px-1.5 py-0.5 text-[12px] text-[#e8a05f] font-mono" {...props}>
        {children}
      </code>
    )
  },
  hr: () => <hr className="my-4 border-[#262B36]" />,
})

const pairMessages = (messages) => {
  const paired = []
  let i = 0
  while (i < messages.length) {
    const current = messages[i]
    const next = messages[i + 1]
    if (current?.role === 'user') {
      paired.push({
        id: `msg-${i}`,
        user: current.content || '',
        bot: next?.role === 'assistant' ? next.content || '' : '',
        source: next?.role === 'assistant' && Array.isArray(next.sources) ? next.sources : [],
      })
      i += next?.role === 'assistant' ? 2 : 1
    } else {
      paired.push({
        id: `msg-${i}`,
        user: null,
        bot: current?.content || '',
        source: Array.isArray(current?.sources) ? current.sources : [],
      })
      i += 1
    }
  }
  return paired
}

const Chat = () => {
  const navigate = useNavigate()
  const { chatId } = useParams()

  const [chatHistory, setChatHistory] = useState([])
  const [loadedChatId, setLoadedChatId] = useState(null)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [inputBarBottom, setInputBarBottom] = useState(0)
  const [userQuery, setUserquery] = useState('')
  const [recentChats, setRecentChats] = useState([])
  const [chatInfo, setChatInfo] = useState({ title: 'New chat', has_documents: false, files: [] })
  const [editingChatId, setEditingChatId] = useState(null)
  const [titleInput, setTitleInput] = useState('')
  const [uploading, setUploading] = useState(false)
  const [uploadStatus, setUploadStatus] = useState('')
  const [sending, setSending] = useState(false)
  const [uploadErrorState, setUploadErrorState] = useState(null)
  const [dismissedWarningChatId, setDismissedWarningChatId] = useState(null)
  const [copiedId, setCopiedId] = useState(null)
  const [expandedSourcesId, setExpandedSourcesId] = useState(null)
  const [activeCitation, setActiveCitation] = useState(null)
  const [activeMode, setActiveMode] = useState('qa')
  const [claimDraft, setClaimDraft] = useState('')
  const [checkingClaims, setCheckingClaims] = useState(false)
  const [claimError, setClaimError] = useState('')
  const [claimReports, setClaimReports] = useState([])

  const loadingMessages = loadedChatId !== chatId
  const editingTitle = editingChatId === chatId
  const uploadError = uploadErrorState?.chatId === chatId ? uploadErrorState.message : ''
  const ocrWarnings = (chatInfo.files || [])
    .filter((f) => typeof f === 'object' && f?.low_confidence && f?.ocr_warning)
    .map((f) => `${f.filename}: ${f.ocr_warning}`)
  const showOcrWarning = ocrWarnings.length > 0 && dismissedWarningChatId !== chatId
  const visibleHistory = loadingMessages ? [] : chatHistory

  const inputBarRef = useRef(null)
  const chatEndRef = useRef(null)
  const fileInputRef = useRef(null)
  const nextMsgIdRef = useRef(0)
  const activeChatIdRef = useRef(chatId)

  useEffect(() => {
    activeChatIdRef.current = chatId
  }, [chatId])

  useEffect(() => {
    let active = true

    const fetchMessages = async () => {
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}/messages`)
        if (res.status === 401) {
          localStorage.removeItem('access_token')
          navigate('/login')
          return
        }
        if (res.status === 400 || res.status === 404) {
          navigate('/')
          return
        }
        const data = await res.json()
        if (!active) return
        if (!Array.isArray(data)) {
          console.log('Unexpected response from /messages:', data)
          setChatHistory([])
          return
        }
        setChatHistory(pairMessages(data))
      } catch (err) {
        console.log(err)
        if (active) {
          setChatHistory([])
        }
      } finally {
        if (active) {
          setLoadedChatId(chatId)
        }
      }
    }
    fetchMessages()
    return () => { active = false }
  }, [chatId, navigate])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [chatHistory])

  // Visual Viewport API — pins input bar exactly above keyboard on mobile
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return

    const updateBarPosition = () => {
      // bottom offset = how much the keyboard has pushed the viewport up
      const bottom = window.innerHeight - vv.height - vv.offsetTop
      setInputBarBottom(Math.max(0, bottom))
    }

    vv.addEventListener('resize', updateBarPosition)
    vv.addEventListener('scroll', updateBarPosition)
    updateBarPosition()

    return () => {
      vv.removeEventListener('resize', updateBarPosition)
      vv.removeEventListener('scroll', updateBarPosition)
    }
  }, [])

  useEffect(() => {
    let active = true
    const fetchRecentChats = async () => {
      try {
        const res = await authFetch(`${API_BASE}/chats`)
        const data = await res.json()
        if (active && res.ok && Array.isArray(data)) {
          setRecentChats(data)
        }
      } catch (err) {
        console.log(err)
      }
    }
    fetchRecentChats()
    return () => { active = false }
  }, [chatId])

  const refreshRecentChats = async () => {
    try {
      const res = await authFetch(`${API_BASE}/chats`)
      const data = await res.json()
      if (res.ok && Array.isArray(data)) {
        setRecentChats(data)
      }
    } catch (err) {
      console.log(err)
    }
  }

  const refreshChatInfo = async (targetChatId) => {
    const res = await authFetch(`${API_BASE}/chats/${targetChatId}`)
    const data = await res.json().catch(() => ({}))
    if (res.ok && activeChatIdRef.current === targetChatId) {
      setChatInfo(data)
    }
    return { res, data }
  }

  const pollUploadJob = async (targetChatId, jobId) => {
    setUploading(true)
    setUploadStatus('queued')
    try {
      while (activeChatIdRef.current === targetChatId) {
        const res = await authFetch(`${API_BASE}/chats/${targetChatId}/upload/${jobId}`)
        if (res.status === 401) {
          localStorage.removeItem('access_token')
          navigate('/login')
          return
        }
        const job = await res.json().catch(() => ({}))
        if (!res.ok) {
          setUploadErrorState({ chatId: targetChatId, message: job.error || 'Failed to check upload status.' })
          return
        }

        const status = job.status || 'processing'
        setUploadStatus(status)

        if (status === 'ready') {
          setDismissedWarningChatId(null)
          await Promise.all([refreshChatInfo(targetChatId), refreshRecentChats()])
          return
        }
        if (status === 'failed') {
          setUploadErrorState({ chatId: targetChatId, message: job.error || 'Failed to process uploaded PDF(s).' })
          return
        }

        await new Promise((resolve) => setTimeout(resolve, 1000))
      }
    } catch (err) {
      console.log(err)
      if (activeChatIdRef.current === targetChatId) {
        setUploadErrorState({ chatId: targetChatId, message: 'Lost connection while processing documents.' })
      }
    } finally {
      if (activeChatIdRef.current === targetChatId) {
        setUploading(false)
        setUploadStatus('')
      }
    }
  }

  useEffect(() => {
    let active = true
    const fetchChatInfo = async () => {
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}`)
        const data = await res.json()
        if (active && res.ok) {
          setChatInfo(data)
          if (Array.isArray(data.active_jobs) && data.active_jobs.length > 0) {
            pollUploadJob(chatId, data.active_jobs[0].job_id)
          }
        }
      } catch (err) {
        console.log(err)
      }
    }
    fetchChatInfo()
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId])

  useEffect(() => {
    let active = true
    const fetchClaimChecks = async () => {
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}/claim-checks`)
        const data = await res.json().catch(() => [])
        if (active && res.ok && Array.isArray(data)) {
          setClaimReports(data)
        }
      } catch (err) {
        console.log(err)
      }
    }
    fetchClaimChecks()
    return () => { active = false }
  }, [chatId])

  const handleNewChat = async () => {
    try {
      const res = await authFetch(`${API_BASE}/chats`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: 'New Chat' })
      })
      const data = await res.json()
      if (!res.ok) {
        console.log('Failed to create chat')
        return
      }
      navigate(`/chat/${data.chat_id}`)
    } catch (err) {
      console.log(err)
    }
  }

  const handleLogout = async () => {
    try {
      const res = await authFetch(`${API_BASE}/logout`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      })
      if (!res.ok) {
        console.log('Logout request returned non-ok status')
      }
    } catch (err) {
      console.log(err)
    } finally {
      localStorage.removeItem('access_token')
      navigate('/login')
    }
  }

  const handleDeleteChat = async (chatIdToDelete) => {
    const confirmed = window.confirm("Delete this chat? This can't be undone.")
    if (!confirmed) return

    try {
      const res = await authFetch(`${API_BASE}/chats/${chatIdToDelete}`, {
        method: 'DELETE'
      })
      if (res.ok) {
        setRecentChats(prev => prev.filter(c => c.chat_id !== chatIdToDelete))
        // If the deleted chat is the current one, go home
        if (chatIdToDelete === chatId) {
          navigate('/')
        }
      }
    } catch (err) {
      console.log(err)
    }
  }

  const handleTitleSave = async () => {
    const trimmed = titleInput.trim()
    if (!trimmed || trimmed === chatInfo.title) {
      setEditingChatId(null)
      return
    }

    try {
      const res = await authFetch(`${API_BASE}/chats/${chatId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: trimmed })
      })
      const data = await res.json()
      if (res.ok) {
        setChatInfo(prev => ({ ...prev, title: data.title }))
        setRecentChats(prev => prev.map(c => c.chat_id === chatId ? { ...c, title: data.title } : c))
      }
    } catch (err) {
      console.log(err)
    } finally {
      setEditingChatId(null)
    }
  }

  const sendMsg = async (userInput) => {
    const trimmed = userInput.trim()
    if (!trimmed || sending || uploading) return

    nextMsgIdRef.current += 1
    const msgId = `local-${nextMsgIdRef.current}`
    const newChat = {
      id: msgId,
      user: trimmed,
      bot: null,
      source: [],
      isError: false,
    }
    setChatHistory(prev => [...prev, newChat])
    setUserquery('')
    setSending(true)

    try {
      const response = await authFetch(`${API_BASE}/chats/${chatId}/query`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          query: trimmed
        }),
      })

      if (response.status === 401) {
        localStorage.removeItem('access_token')
        navigate('/login')
        return
      }

      const data = await response.json().catch(() => ({}))
      if (!response.ok) {
        if (response.status === 404) {
          setChatInfo(prev => ({ ...prev, has_documents: false, files: [] }))
        }
        const errorText = data.error || data.message || 'Failed to get a response. Please try again.'
        setChatHistory(prev => prev.map(chat =>
          chat.id === msgId ? { ...chat, bot: errorText, isError: true } : chat
        ))
        return
      }

      setChatHistory(prev => prev.map(chat =>
        chat.id === msgId
          ? { ...chat, bot: data.answer || '', source: Array.isArray(data.sources) ? data.sources : [] }
          : chat
      ))
    } catch (err) {
      console.log(err)
      setChatHistory(prev => prev.map(chat =>
        chat.id === msgId
          ? { ...chat, bot: 'Network error: failed to reach the server. Please try again.', isError: true }
          : chat
      ))
    } finally {
      setSending(false)
    }
  }

  const handleCopyResponse = async (id, text) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedId(id)
      setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1800)
    } catch (err) {
      console.log(err)
    }
  }

  const handleFileChange = (e) => {
    const selectedFiles = Array.from(e.target.files || [])
    e.target.value = ''
    if (selectedFiles.length === 0) return
    uploadFiles(selectedFiles)
  }

  const uploadFiles = async (selectedFiles) => {
    setUploadErrorState(null)
    setUploading(true)
    setUploadStatus('queued')

    const targetChatId = chatId
    const formData = new FormData()
    selectedFiles.forEach(file => formData.append('files', file))

    try {
      const response = await authFetch(`${API_BASE}/chats/${targetChatId}/upload`, {
        method: 'POST',
        body: formData,
      })

      if (response.status === 401) {
        localStorage.removeItem('access_token')
        navigate('/login')
        return
      }

      const data = await response.json().catch(() => ({}))
      if (!response.ok) {
        setUploadErrorState({ chatId: targetChatId, message: data.error || data.message || 'Failed to upload documents.' })
        setUploading(false)
        setUploadStatus('')
        return
      }

      if (response.status === 202 && data.job_id) {
        await pollUploadJob(targetChatId, data.job_id)
        return
      }

      await refreshChatInfo(targetChatId)
      setUploading(false)
      setUploadStatus('')
    } catch (err) {
      console.log(err)
      setUploadErrorState({ chatId: targetChatId, message: 'Network error while uploading documents. Please try again.' })
      setUploading(false)
      setUploadStatus('')
    }
  }

  const handleDeleteFile = async (fileId, filename) => {
    if (!fileId) return
    const confirmed = window.confirm(`Remove "${filename}" from this chat?`)
    if (!confirmed) return

    setUploadErrorState(null)
    try {
      const res = await authFetch(`${API_BASE}/chats/${chatId}/files/${fileId}`, {
        method: 'DELETE',
      })
      if (res.status === 401) {
        localStorage.removeItem('access_token')
        navigate('/login')
        return
      }
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setUploadErrorState({ chatId, message: data.error || 'Failed to remove file.' })
        return
      }
      setChatInfo((prev) => {
        const nextFiles = (prev.files || []).filter((f) => (typeof f === 'object' ? f.file_id !== fileId : f !== filename))
        return { ...prev, files: nextFiles, has_documents: nextFiles.length > 0 }
      })
    } catch (err) {
      console.log(err)
      setUploadErrorState({ chatId, message: 'Network error while removing file.' })
    }
  }

  const handleCheckClaims = async (e) => {
    e.preventDefault()
    const trimmed = claimDraft.trim()
    if (!trimmed || checkingClaims || uploading) return

    setClaimError('')
    setCheckingClaims(true)
    try {
      const res = await authFetch(`${API_BASE}/chats/${chatId}/check-claims`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ draft: trimmed }),
      })
      if (res.status === 401) {
        localStorage.removeItem('access_token')
        navigate('/login')
        return
      }
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setClaimError(data.error || 'Failed to check claims.')
        return
      }
      setClaimReports((prev) => [data, ...prev])
      setClaimDraft('')
    } catch (err) {
      console.log(err)
      setClaimError('Network error while checking claims.')
    } finally {
      setCheckingClaims(false)
    }
  }



  return ( 
    <div className='mainCont flex relative w-full' style={{height: '100dvh', overflow: 'hidden'}}>

      {/* Mobile sidebar overlay */}
      {sidebarOpen && (
        <div
          className='fixed inset-0 bg-black/60 z-20 lg:hidden'
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* SideBar */}
      <div className={`
        fixed lg:sticky top-0 left-0 z-30
        bg-[#12151B] flex flex-col h-screen border-r border-[#262B36]
        transition-all duration-300 ease-in-out
        ${sidebarCollapsed ? 'lg:w-0 lg:min-w-0 lg:opacity-0 lg:overflow-hidden lg:border-r-0 lg:p-0' : 'w-72 lg:w-64 xl:w-72 shrink-0'}
        ${sidebarOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}
      `}>

        <div className='flex items-center gap-3 border-b border-[#262B36] px-4 py-4 cursor-pointer'>  
            <div className="logo w-10 h-10 p-2 shrink-0" onClick={() => navigate('/')}>更</div>
            <div className='flex flex-col items-start flex-1 min-w-0' onClick={() => navigate('/')}>
                <h1 className='text-base font-semibold text-white leading-tight'>Koshin</h1>
                <p className='text-gray-500 text-[11px] leading-tight'>AI grounded in your docs</p>
            </div>
            {/* Close button for mobile */}
            <button
              className='lg:hidden text-gray-500 hover:text-white p-1'
              onClick={() => setSidebarOpen(false)}
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M18 6L6 18M6 6l12 12" strokeLinecap="round"/>
              </svg>
            </button>
            {/* Collapse button for desktop */}
            <button
              className='hidden lg:block text-gray-500 hover:text-white p-1 transition-colors'
              onClick={() => setSidebarCollapsed(true)}
              title="Collapse sidebar"
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M11 19l-7-7 7-7" strokeLinecap="round" strokeLinejoin="round"/>
                <path d="M18 19l-7-7 7-7" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
        </div>

        <div className='flex-1 overflow-y-auto px-3 py-4 flex flex-col gap-1'>
          <button
            className='w-full p-2.5 rounded-lg border border-[#2A2E38] flex items-center gap-2 text-gray-300 font-medium text-sm cursor-pointer hover:bg-[#1a1d26] hover:text-white transition-colors mb-4'
            onClick={() => { handleNewChat(); setSidebarOpen(false) }}
          >
            <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M12 5v14M5 12h14" strokeLinecap="round"/>
            </svg>
            New Chat
          </button>

          <p className='text-gray-500 text-[11px] font-medium tracking-widest uppercase mb-1 px-2'>Recents</p>

          {recentChats.map(ech => (
            <div
              key={ech.chat_id}
              className={`group px-3 py-2 rounded-lg cursor-pointer transition-colors flex items-center justify-between gap-1 ${ech.chat_id === chatId ? 'bg-[#1E222B] text-white' : 'hover:bg-[#1a1d26] text-gray-400 hover:text-gray-200'}`}
              onClick={() => { navigate(`/chat/${ech.chat_id}`); setSidebarOpen(false) }}
            >
              <h2 className='text-sm font-normal tracking-wide truncate flex-1 min-w-0'>{ech.title}</h2>
              <button
                className='
                  text-gray-600 hover:text-red-400 transition-all duration-150
                  p-1 rounded-md hover:bg-red-400/10 shrink-0
                  sm:opacity-0 sm:group-hover:opacity-100
                '
                onClick={(e) => { e.stopPropagation(); handleDeleteChat(ech.chat_id) }}
                title="Delete chat"
              >
                <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>
            </div>
          ))}
        </div>

        <p className='text-[10px] text-gray-700 text-center pb-1 tracking-wide'>
          A <span className='text-gray-600 font-medium'>Zeroprof</span> product
        </p>
        <button onClick={handleLogout} className='text-gray-400 text-sm font-normal tracking-wide cursor-pointer py-4 border-t border-[#262B36] w-full hover:text-white transition-colors'>
          Log out
        </button>

      </div>

      {/* Main chat area */}
      <div className="flex-1 flex flex-col min-w-0" style={{height: '100dvh', overflow: 'hidden'}}>

        {/* Hidden shared PDF input */}
        <input ref={fileInputRef} type="file" hidden multiple accept='.pdf' disabled={uploading} onChange={handleFileChange}/>

        {/* Chat header — centered title & spacious 2-row stack on mobile, single row on desktop */}
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3.5 md:gap-4 px-5 sm:px-6 py-4 border-b border-[#1E222B] w-full bg-[#0B0D11] shrink-0">
          <div className='flex items-center min-w-0 flex-1 gap-3'>
            <button
              className={`text-gray-400 hover:text-white transition-colors w-8 h-8 flex items-center justify-center rounded-lg hover:bg-[#171A21] shrink-0 ${sidebarCollapsed ? 'block' : 'lg:hidden'}`}
              onClick={() => {
                if (window.innerWidth >= 1024) {
                  setSidebarCollapsed(false)
                } else {
                  setSidebarOpen(true)
                }
              }}
              aria-label="Open sidebar"
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M3 12h18M3 6h18M3 18h18" strokeLinecap="round"/>
              </svg>
            </button>
            <div className='flex flex-col min-w-0 flex-1 overflow-hidden px-1 md:px-0'>
              {editingTitle ? (
                <input
                  className='text-[15px] sm:text-base text-[#e9e9e9] font-medium bg-transparent border-b border-[#d98c4a] outline-none w-full max-w-xs py-0.5 text-center md:text-left mx-auto md:mx-0'
                  value={titleInput}
                  autoFocus
                  onChange={(e) => setTitleInput(e.target.value)}
                  onBlur={handleTitleSave}
                  onKeyDown={(e) => e.key === 'Enter' && handleTitleSave()}
                />
              ) : (
                <h1
                  className='text-[15px] sm:text-base text-[#e9e9e9] font-medium leading-snug cursor-pointer hover:underline truncate text-center md:text-left'
                  onClick={() => { setTitleInput(chatInfo.title); setEditingChatId(chatId) }}
                  title={chatInfo.title}
                >
                  {chatInfo.title}
                </h1>
              )}
              {chatInfo.has_documents && chatInfo.files?.length > 0 && (
                <div className='hidden md:flex flex-wrap items-center gap-2 mt-1.5'>
                  {chatInfo.files.map((file, idx) => {
                    const isObj = typeof file === 'object' && file !== null
                    const fileId = isObj ? file.file_id : null
                    const fileName = isObj ? file.filename : file
                    const lowConf = isObj && Boolean(file.low_confidence)
                    return (
                      <span
                        key={fileId || `${fileName}-${idx}`}
                        title={lowConf ? (file.ocr_warning || 'Low OCR confidence') : fileName}
                        className={`inline-flex items-center gap-1.5 text-[11px] font-normal tracking-wide rounded-md px-2 py-0.5 max-w-[220px] border ${
                          lowConf
                            ? 'text-amber-300 bg-amber-500/10 border-amber-500/35'
                            : 'text-[#d98c4a] bg-[#d98c4a]/10 border-[#d98c4a]/25'
                        }`}
                      >
                        {lowConf && <span className='shrink-0'>!</span>}
                        <span className='truncate'>{fileName}</span>
                        {fileId && (
                          <button
                            type='button'
                            onClick={() => handleDeleteFile(fileId, fileName)}
                            className='text-[#d98c4a]/70 hover:text-red-400 cursor-pointer shrink-0 leading-none pl-0.5'
                            title={`Remove ${fileName}`}
                            aria-label={`Remove ${fileName}`}
                          >
                            ×
                          </button>
                        )}
                      </span>
                    )
                  })}
                </div>
              )}
            </div>
            {/* Symmetrical spacer on mobile so chat title sits dead center */}
            <div className='w-8 h-8 shrink-0 md:hidden' aria-hidden='true' />
          </div>
          <div className='flex items-center justify-end shrink-0 w-full md:w-auto'>
            <div className='grid grid-cols-2 md:flex items-center w-full md:w-auto rounded-xl md:rounded-lg border border-[#2A2E38] bg-[#12151B] p-1 md:p-0.5 gap-1 md:gap-0'>
              <button
                type='button'
                onClick={() => setActiveMode('qa')}
                className={`text-xs md:text-[11px] font-medium px-3 py-1.5 md:px-2.5 md:py-1 rounded-lg md:rounded-md transition-colors cursor-pointer whitespace-nowrap text-center ${
                  activeMode === 'qa' ? 'bg-[#d98c4a] text-[#0B0D11]' : 'text-gray-400 hover:text-white'
                }`}
              >
                Ask Q&amp;A
              </button>
              <button
                type='button'
                onClick={() => setActiveMode('claims')}
                className={`text-xs md:text-[11px] font-medium px-3 py-1.5 md:px-2.5 md:py-1 rounded-lg md:rounded-md transition-colors cursor-pointer whitespace-nowrap text-center ${
                  activeMode === 'claims' ? 'bg-[#d98c4a] text-[#0B0D11]' : 'text-gray-400 hover:text-white'
                }`}
              >
                Check Claims
              </button>
            </div>
          </div>
        </div>

        {showOcrWarning && (
          <div className='mx-4 sm:mx-6 mt-4 max-w-3xl self-center w-[calc(100%-2rem)] sm:w-[calc(100%-3rem)] bg-amber-500/10 border border-amber-500/30 rounded-xl px-4 py-3 text-xs leading-relaxed text-amber-300 flex items-center justify-between gap-3'>
            <span>{ocrWarnings.join(' | ')}</span>
            <button
              type='button'
              className='text-amber-200 hover:text-white shrink-0 p-1'
              onClick={() => setDismissedWarningChatId(chatId)}
              aria-label='Dismiss OCR warning'
            >
              ✕
            </button>
          </div>
        )}

        {uploadError && (
          <div className='mx-4 sm:mx-6 mt-4 max-w-3xl self-center w-[calc(100%-2rem)] sm:w-[calc(100%-3rem)] bg-red-500/10 border border-red-500/25 rounded-xl px-4 py-3 text-xs leading-relaxed text-red-400 flex items-center justify-between gap-3'>
            <span>{uploadError}</span>
            <button
              type='button'
              className='text-red-300 hover:text-white shrink-0 p-1'
              onClick={() => setUploadErrorState(null)}
              aria-label='Dismiss upload error'
            >
              ✕
            </button>
          </div>
        )}

        {/* Claim Checking Mode */}
        {!uploading && activeMode === 'claims' && (
          <div className='flex-1 overflow-y-auto px-5 sm:px-6 py-7 sm:py-8 max-w-3xl mx-auto w-full'>
            <form onSubmit={handleCheckClaims} className='bg-[#12151B] border border-[#262B36] rounded-2xl p-5 mb-7'>
              <h2 className='text-base font-medium text-white mb-1.5'>Draft Claim Verification</h2>
              <p className='text-xs sm:text-[13px] leading-relaxed text-gray-400 mb-4'>
                Paste a draft below. Koshin splits it into single claims, checks numbers and dates in code, and labels each Supported, Contradicted, or Not found.
              </p>
              <textarea
                rows={4}
                disabled={checkingClaims || !chatInfo.has_documents}
                value={claimDraft}
                onChange={(e) => setClaimDraft(e.target.value)}
                placeholder={chatInfo.has_documents ? 'Paste your draft paragraph or bullet points here...' : 'Add a PDF document before checking claims...'}
                className='w-full bg-[#171A21] border border-[#2A2E38] focus:border-[#d98c4a] outline-none rounded-xl p-3.5 text-sm leading-relaxed text-gray-200 placeholder-gray-500 resize-y disabled:opacity-50'
              />
              {claimError && (
                <p className='mt-2.5 text-xs text-red-400 leading-relaxed'>{claimError}</p>
              )}
              <div className='flex items-center justify-between gap-3 mt-4'>
                <button
                  type='button'
                  disabled={uploading}
                  onClick={() => fileInputRef.current?.click()}
                  className='inline-flex items-center gap-1.5 text-xs font-medium text-gray-300 hover:text-white bg-[#171A21] border border-[#2A2E38] hover:border-[#3A3E48] px-3.5 py-2.5 rounded-xl transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed shrink-0'
                >
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  <span>Add docs</span>
                </button>
                <button
                  type='submit'
                  disabled={checkingClaims || !chatInfo.has_documents || !claimDraft.trim()}
                  className='bg-[#d98c4a] hover:bg-[#c97d3c] disabled:bg-[#2a2d35] disabled:text-gray-500 text-[#0B0D11] text-xs font-semibold px-5 py-2.5 rounded-xl transition-colors cursor-pointer disabled:cursor-not-allowed'
                >
                  {checkingClaims ? 'Verifying claims...' : 'Check Claims'}
                </button>
              </div>
            </form>

            {claimReports.length === 0 && (
              <p className='text-center text-xs sm:text-sm text-gray-500 py-8'>
                No claim checks run in this chat yet.
              </p>
            )}

            <div className='flex flex-col gap-6'>
              {claimReports.map((report, rIdx) => (
                <div key={report.check_id || rIdx} className='bg-[#12151B] border border-[#262B36] rounded-2xl p-4 sm:p-5'>
                  <div className='flex flex-wrap items-center justify-between gap-2.5 pb-3.5 mb-4 border-b border-[#1E222B]'>
                    <span className='text-xs sm:text-[13px] font-medium text-gray-300'>
                      Claim Report ({report.summary?.total ?? report.claims?.length ?? 0} claims)
                    </span>
                    <div className='flex flex-wrap gap-2 text-[11px]'>
                      <span className='px-2.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'>
                        {report.summary?.Supported ?? 0} Supported
                      </span>
                      <span className='px-2.5 py-0.5 rounded-full bg-red-500/15 text-red-300 border border-red-500/30'>
                        {report.summary?.Contradicted ?? 0} Contradicted
                      </span>
                      <span className='px-2.5 py-0.5 rounded-full bg-gray-500/15 text-gray-300 border border-gray-500/30'>
                        {report.summary?.['Not found'] ?? 0} Not found
                      </span>
                    </div>
                  </div>

                  <div className='flex flex-col gap-4'>
                    {(report.claims || []).map((item, cIdx) => {
                      const labelStyle =
                        item.label === 'Supported'
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                          : item.label === 'Contradicted'
                            ? 'bg-red-500/15 text-red-300 border-red-500/35'
                            : 'bg-gray-500/15 text-gray-300 border-gray-500/35'
                      const numStatus = item.numeric_date_check?.status
                      return (
                        <div key={cIdx} className='bg-[#171A21] border border-[#242834] rounded-xl p-4'>
                          <div className='flex items-start justify-between gap-2.5 mb-2'>
                            <p className='text-sm text-gray-100 font-medium leading-relaxed'>{item.claim}</p>
                            <span className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full border shrink-0 ${labelStyle}`}>
                              {item.label}
                            </span>
                          </div>
                          {item.explanation && (
                            <p className='text-xs sm:text-[13px] text-gray-400 leading-relaxed mb-3'>{item.explanation}</p>
                          )}
                          {numStatus && numStatus !== 'not_applicable' && (
                            <div className='mb-3'>
                              <span
                                className={`inline-block text-[11px] leading-relaxed px-2.5 py-1 rounded-md border ${
                                  numStatus === 'passed'
                                    ? 'text-emerald-300 bg-emerald-500/10 border-emerald-500/25'
                                    : numStatus === 'mismatch'
                                      ? 'text-red-300 bg-red-500/10 border-red-500/25'
                                      : 'text-amber-300 bg-amber-500/10 border-amber-500/25'
                                }`}
                              >
                                {numStatus === 'passed'
                                  ? 'Numbers & dates verified in code'
                                  : numStatus === 'mismatch'
                                    ? `Numeric/date mismatch: ${(item.numeric_date_check?.mismatches || []).join('; ')}`
                                    : `Numbers/dates unconfirmed: ${(item.numeric_date_check?.mismatches || []).join('; ')}`}
                              </span>
                            </div>
                          )}
                          {Array.isArray(item.evidence) && item.evidence.length > 0 && (
                            <div className='flex flex-wrap gap-2 mt-1.5'>
                              {item.evidence.map((ev, eIdx) => {
                                const canOpen = Boolean(ev.file_id && ev.page)
                                return (
                                  <button
                                    key={eIdx}
                                    type='button'
                                    disabled={!canOpen}
                                    onClick={() => canOpen && setActiveCitation(ev)}
                                    title={ev.quote ? `"${ev.quote}"` : undefined}
                                    className={`flex items-center gap-1.5 bg-[#12151B] border border-[#262B36] px-3 py-1.5 rounded-lg text-[11px] ${
                                      canOpen ? 'hover:border-[#d98c4a]/60 cursor-pointer' : 'opacity-80 cursor-default'
                                    }`}
                                  >
                                    <span className='text-gray-200 truncate max-w-[140px]'>{ev.file || 'Unknown'}</span>
                                    {ev.page && <span className='text-gray-500'>p.{ev.page}</span>}
                                    <span
                                      className={`text-[10px] px-1.5 py-0.5 rounded ${
                                        ev.verified ? 'text-emerald-300 bg-emerald-500/15' : 'text-amber-300 bg-amber-500/15'
                                      }`}
                                    >
                                      {ev.verified ? 'Verified' : 'Unverified'}
                                    </span>
                                  </button>
                                )
                              })}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Chat messages */}
        {!uploading && activeMode === 'qa' && visibleHistory.length > 0 && (
          <div
            className='flex-1 flex flex-col justify-start px-5 sm:px-6 py-7 sm:py-9 overflow-y-auto max-w-3xl mx-auto w-full'
            style={{ WebkitOverflowScrolling: 'touch', paddingBottom: `calc(92px + ${inputBarBottom}px)` }}
          >
            {visibleHistory.map((ech) => (
              <div className='flex flex-col mb-8 sm:mb-10' key={ech.id}>
                {ech.user !== null && (
                  <p className='bg-[#2A2E38] px-4 py-3 rounded-2xl text-gray-100 text-[14px] self-end mb-5 sm:mb-6 max-w-[88%] sm:max-w-xl leading-[1.6] whitespace-pre-wrap'>{ech.user}</p>
                )}
                <div className='group/msg'>
                  <div className={`text-[14px] self-start prose prose-invert prose-sm max-w-none leading-[1.7] rag-prose ${ech.isError ? 'text-red-400' : 'text-gray-300'}`}>
                    {ech.bot === null ? (
                      <div className='flex items-center gap-2.5 py-3 text-xs sm:text-sm text-gray-500'>
                        <div className='flex gap-1.5'>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.3s]'></span>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.15s]'></span>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce'></span>
                        </div>
                        <span>Searching documents...</span>
                      </div>
                    ) : (
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm]}
                        components={createMarkdownComponents(ech.source, (cit) => {
                          if (cit) setActiveCitation(cit)
                        })}
                      >
                        {linkifyCitations(sanitizeMarkdown(ech.bot), ech.source)}
                      </ReactMarkdown>
                    )}
                  </div>

                  {ech.bot !== null && !ech.isError && (() => {
                    const sources = ech.source || []
                    const verifiedCount = sources.filter((s) => s.status === 'verified' || s.verified === true).length
                    const unverifiedCount = sources.length - verifiedCount
                    const isExpanded = expandedSourcesId === ech.id
                    return (
                      <div className='mt-5 pt-3.5 border-t border-[#181B23]'>
                        <div className='flex items-center justify-between gap-3'>
                          {sources.length > 0 ? (
                            <button
                              type='button'
                              onClick={() => setExpandedSourcesId(isExpanded ? null : ech.id)}
                              className='inline-flex items-center gap-2 text-xs text-gray-400 hover:text-gray-200 bg-[#14171F] hover:bg-[#191D28] border border-[#242936] px-3 py-1.5 rounded-lg transition-colors cursor-pointer'
                            >
                              <span>Sources ({sources.length})</span>
                              <span className='text-emerald-400'>{verifiedCount} Verified</span>
                              {unverifiedCount > 0 && (
                                <span className='text-amber-400'>{unverifiedCount} Unverified</span>
                              )}
                              <span className='text-gray-500 text-[10px] ml-0.5'>{isExpanded ? '▴' : '▾'}</span>
                            </button>
                          ) : (
                            <span />
                          )}
                          <button
                            type='button'
                            onClick={() => handleCopyResponse(ech.id, ech.bot)}
                            className='text-xs text-gray-500 hover:text-gray-200 px-2.5 py-1.5 rounded-lg hover:bg-[#1A1E28] transition-colors cursor-pointer shrink-0'
                            title='Copy answer'
                          >
                            {copiedId === ech.id ? 'Copied' : 'Copy'}
                          </button>
                        </div>

                        {isExpanded && sources.length > 0 && (
                          <div className='flex flex-wrap gap-2 mt-3'>
                            {sources.map((source, idx) => {
                              const isVerified = source.status === 'verified' || source.verified === true
                              const canOpen = Boolean(source.file_id && source.page)
                              return (
                                <button
                                  key={idx}
                                  type='button'
                                  onClick={() => setActiveCitation(source)}
                                  title={source.quote ? `"${source.quote}"` : undefined}
                                  className={`inline-flex items-center gap-1.5 bg-[#14171F] border border-[#262B36] px-2.5 py-1.5 rounded-lg text-[11px] transition-colors ${
                                    canOpen ? 'hover:border-[#d98c4a]/60 cursor-pointer' : 'opacity-80 cursor-pointer'
                                  }`}
                                >
                                  {source.citation_num && (
                                    <span className='text-[10px] font-semibold text-gray-400'>[{source.citation_num}]</span>
                                  )}
                                  <img src={docImage} alt="" className="h-3 w-3 shrink-0 opacity-80" />
                                  <span className='text-gray-300 max-w-[130px] truncate'>
                                    {source.file || 'Unknown'}
                                  </span>
                                  {source.page && (
                                    <span className='text-gray-500'>p.{source.page}</span>
                                  )}
                                  <span
                                    className={`text-[10px] font-medium px-1.5 py-0.5 rounded ${
                                      isVerified
                                        ? 'text-emerald-300 bg-emerald-500/15'
                                        : 'text-amber-300 bg-amber-500/15'
                                    }`}
                                  >
                                    {isVerified ? 'Verified' : 'Unverified'}
                                  </span>
                                </button>
                              )
                            })}
                          </div>
                        )}
                      </div>
                    )
                  })()}
                </div>
              </div>
            ))}
            <div ref={chatEndRef} />
          </div>
        )}

        {!uploading && activeMode === 'qa' && loadingMessages && (
          <div className='flex-1 flex justify-center items-center w-full px-6' style={{paddingBottom: `calc(80px + ${inputBarBottom}px)`}}>
            <div className='flex gap-1.5'>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.3s]'></span>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.15s]'></span>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce'></span>
            </div>
          </div>
        )}

        {!uploading && activeMode === 'qa' && !loadingMessages && visibleHistory.length === 0 && (
          <div className='flex-1 flex flex-col justify-center items-center w-full px-5 sm:px-6 py-8 text-center' style={{paddingBottom: `calc(92px + ${inputBarBottom}px)`}}>
            {chatInfo.has_documents && chatInfo.files?.length > 0 ? (
              <>
                <span className='text-[11px] font-medium tracking-wider uppercase text-[#d98c4a] bg-[#d98c4a]/10 border border-[#d98c4a]/25 px-3 py-1 rounded-full mb-4'>
                  Documents ready
                </span>
                <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-2.5'>Ask anything about your docs</h2>
                <p className='text-xs sm:text-sm max-w-md text-gray-500 mb-6 leading-relaxed break-words'>
                  Grounded in:{' '}
                  <span className='text-gray-300'>
                    {chatInfo.files.map((f) => (typeof f === 'object' ? f.filename : f)).join(', ')}
                  </span>
                </p>
                <div className='flex flex-wrap justify-center gap-2.5 max-w-xl'>
                  {STARTER_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type='button'
                      onClick={() => sendMsg(prompt)}
                      className='text-xs text-gray-300 hover:text-white bg-[#14171F] hover:bg-[#1B1F29] border border-[#262B36] hover:border-[#d98c4a]/50 rounded-xl px-4 py-2.5 transition-colors cursor-pointer'
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </>
            ) : (
              <>
                <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-3'>Ask your document anything</h2>
                <p className='text-sm max-w-sm sm:max-w-md font-normal leading-relaxed tracking-wide text-gray-500 mb-6'>
                  Attach one or more PDFs, then ask questions. Answers are grounded strictly in your uploaded documents with page citations.
                </p>
                <button
                  type='button'
                  onClick={() => fileInputRef.current?.click()}
                  className='text-xs font-medium text-[#0B0D11] bg-[#d98c4a] hover:bg-[#c97d3c] rounded-xl px-5 py-2.5 transition-colors cursor-pointer'
                >
                  Attach PDF documents
                </button>
              </>
            )}
          </div>
        )}

        {uploading && (
          <div className='flex-1 flex flex-col justify-center items-center w-full px-6 text-center' style={{paddingBottom: `calc(80px + ${inputBarBottom}px)`}}>
            <div className='flex gap-1.5 mb-4'>
              <span className='w-2 h-2 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.3s]'></span>
              <span className='w-2 h-2 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.15s]'></span>
              <span className='w-2 h-2 bg-[#d98c4a] rounded-full animate-bounce'></span>
            </div>
            <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-2'>
              {uploadStatus === 'queued' ? 'Upload queued...' : 'Processing documents...'}
            </h2>
            <p className='text-sm font-normal tracking-wide text-gray-500'>
              Please wait while your PDFs are indexed.
            </p>
          </div>
        )}
        
        {/* Footer input — sticky at bottom of chat area, centered within content */}
        {activeMode === 'qa' && (
        <div
          ref={inputBarRef}
          className='flex w-full justify-center px-4 sm:px-6 bg-[#0B0D11] shrink-0'
          style={{
            paddingTop: '12px',
            paddingBottom: `calc(14px + env(safe-area-inset-bottom))`,
            marginBottom: inputBarBottom > 0 ? inputBarBottom : 0,
            transition: 'margin-bottom 0.05s ease-out',
          }}
        >
          <div className='flex items-center gap-2 w-full max-w-3xl bg-[#171A21] border border-[#2A2E38] rounded-2xl px-2.5 sm:px-3 py-1.5 shadow-xl transition-colors focus-within:border-[#3A3E48]'>
            <button
              type='button'
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
              title='Add documents (PDF)'
              aria-label='Add documents'
              className='text-gray-400 hover:text-white hover:bg-[#222733] disabled:opacity-50 disabled:cursor-not-allowed w-9 h-9 rounded-xl flex items-center justify-center cursor-pointer transition-colors shrink-0'
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
            <input
              id='inputBox'
              type="text"
              disabled={uploading || sending}
              className='flex-1 bg-transparent outline-none text-gray-200 text-sm placeholder-gray-500 py-2.5 leading-normal min-w-0 disabled:opacity-50'
              placeholder={chatInfo.has_documents ? 'Ask a question about your documents...' : 'Add a PDF document to start chatting...'}
              onChange={(e)=> setUserquery(e.target.value)}
              value={userQuery}
              onKeyDown={(e)=> e.key === 'Enter' && !uploading && !sending && userQuery.trim() && sendMsg(userQuery)}
            />
            <button
              id='sendBtn'
              disabled={uploading || sending || !userQuery.trim()}
              className='bg-[#d98c4a] text-[#0B0D11] disabled:bg-[#2a2d35] disabled:text-gray-500 disabled:cursor-not-allowed w-9 h-9 rounded-xl flex items-center justify-center cursor-pointer transition-colors shrink-0'
              onClick={()=> !uploading && !sending && userQuery.trim() && sendMsg(userQuery)}
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M12 19V5M5 12l7-7 7 7" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
          </div>
        </div>
        )}
      </div>

      {activeCitation && (
        <PdfCitationModal
          key={`${activeCitation.file_id || 'none'}-${activeCitation.page || 1}-${activeCitation.citation_num || 0}`}
          chatId={chatId}
          citation={activeCitation}
          onClose={() => setActiveCitation(null)}
        />
      )}
    </div>
  )
}

export default Chat