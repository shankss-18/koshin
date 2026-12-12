import { useEffect, useRef, useState } from 'react'
import './chat.css'
import docImage from './icons/doc-icon.png'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useNavigate, useParams } from 'react-router-dom'
import API_BASE from '../../config'
import authFetch from '../../authFetch'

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

const markdownComponents = {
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
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-[#d98c4a] underline decoration-[#d98c4a]/50 hover:decoration-[#d98c4a] transition-colors"
    >
      {children}
    </a>
  ),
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
}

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
  const [sending, setSending] = useState(false)
  const [uploadErrorState, setUploadErrorState] = useState(null)
  const [copiedId, setCopiedId] = useState(null)

  const loadingMessages = loadedChatId !== chatId
  const editingTitle = editingChatId === chatId
  const uploadError = uploadErrorState?.chatId === chatId ? uploadErrorState.message : ''
  const visibleHistory = loadingMessages ? [] : chatHistory

  const inputBarRef = useRef(null)
  const chatEndRef = useRef(null)
  const fileInputRef = useRef(null)
  const nextMsgIdRef = useRef(0)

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

  useEffect(() => {
    let active = true
    const fetchChatInfo = async () => {
      try {
        const res = await authFetch(`${API_BASE}/chats/${chatId}`)
        const data = await res.json()
        if (active && res.ok) {
          setChatInfo(data)
        }
      } catch (err) {
        console.log(err)
      }
    }
    fetchChatInfo()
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

    const formData = new FormData()
    selectedFiles.forEach(file => formData.append('files', file))

    try {
      const response = await authFetch(`${API_BASE}/chats/${chatId}/upload`, {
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
        setUploadErrorState({ chatId, message: data.error || data.message || 'Failed to upload documents.' })
        return
      }

      setChatInfo(prev => ({
        ...prev,
        has_documents: true,
        files: data.files || selectedFiles.map(f => f.name)
      }))
    } catch (err) {
      console.log(err)
      setUploadErrorState({ chatId, message: 'Network error while uploading documents. Please try again.' })
    } finally {
      setUploading(false)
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

        {/* Chat header — shown on all screen sizes, now includes sidebar toggle */}
        <div className="flex justify-between items-center px-4 sm:px-6 py-3 sm:py-4 border-b border-[#1E222B] w-full bg-[#0B0D11]">
          <div className='flex items-center min-w-0 flex-1 mr-3 gap-3'>
            <button
              className={`text-gray-400 hover:text-white transition-colors p-1 shrink-0 ${sidebarCollapsed ? 'block' : 'lg:hidden'}`}
              onClick={() => {
                if (window.innerWidth >= 1024) {
                  setSidebarCollapsed(false)
                } else {
                  setSidebarOpen(true)
                }
              }}
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M3 12h18M3 6h18M3 18h18" strokeLinecap="round"/>
              </svg>
            </button>
            <div className='flex flex-col min-w-0'>
              {editingTitle ? (
                <input
                  className='text-sm sm:text-base text-[#e9e9e9] font-medium bg-transparent border-b border-[#d98c4a] outline-none w-full max-w-xs'
                  value={titleInput}
                  autoFocus
                  onChange={(e) => setTitleInput(e.target.value)}
                  onBlur={handleTitleSave}
                  onKeyDown={(e) => e.key === 'Enter' && handleTitleSave()}
                />
              ) : (
                <h1
                  className='text-sm sm:text-base text-[#e9e9e9] font-medium cursor-pointer hover:underline truncate'
                  onClick={() => { setTitleInput(chatInfo.title); setEditingChatId(chatId) }}
                >
                  {chatInfo.title}
                </h1>
              )}
              {chatInfo.has_documents && chatInfo.files?.length > 0 && (
                <p className='text-[10px] font-normal tracking-wide text-[#d98c4a] truncate mt-0.5 max-w-[200px] sm:max-w-sm'>{chatInfo.files.join(', ')}</p>
              )}
            </div>
          </div>
          <label className={`flex items-center gap-1.5 text-gray-400 text-xs font-medium tracking-wide transition-colors border border-[#2A2E38] rounded-lg px-2.5 sm:px-3 py-1.5 shrink-0 whitespace-nowrap ${uploading ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer hover:text-white hover:border-[#3A3E48]'}`}>
            <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
            <input ref={fileInputRef} type="file" hidden multiple accept='.pdf' disabled={uploading} onChange={handleFileChange}/>
            <span className='hidden sm:inline'>{chatInfo.has_documents ? 'Replace' : 'Attach'} docs</span>
            <span className='sm:hidden'>{chatInfo.has_documents ? 'Replace' : 'Attach'}</span>
          </label>
        </div>

        {uploadError && (
          <div className='mx-4 sm:mx-6 mt-3 max-w-3xl self-center w-[calc(100%-2rem)] sm:w-[calc(100%-3rem)] bg-red-500/10 border border-red-500/25 rounded-xl px-4 py-2 text-xs text-red-400 flex items-center justify-between gap-2'>
            <span>{uploadError}</span>
            <button
              type='button'
              className='text-red-300 hover:text-white shrink-0'
              onClick={() => setUploadErrorState(null)}
              aria-label='Dismiss upload error'
            >
              ✕
            </button>
          </div>
        )}

        {/* Chat messages */}
        {!uploading && visibleHistory.length > 0 && (
          <div
            className='flex-1 flex flex-col justify-start px-4 sm:px-6 py-6 sm:py-8 overflow-y-auto max-w-3xl mx-auto w-full'
            style={{ WebkitOverflowScrolling: 'touch', paddingBottom: `calc(80px + ${inputBarBottom}px)` }}
          >
            {visibleHistory.map((ech) => (
              <div className='flex flex-col mb-6 sm:mb-8' key={ech.id}>
                {ech.user !== null && (
                  <p className='bg-[#2A2E38] px-3.5 sm:px-4 py-2.5 rounded-2xl text-gray-100 text-[13px] sm:text-[14px] self-end mb-4 max-w-[85%] sm:max-w-xl leading-relaxed whitespace-pre-wrap'>{ech.user}</p>
                )}
                <div className='group/msg'>
                  <div className={`text-[13px] sm:text-[14px] self-start prose prose-invert prose-sm max-w-none leading-relaxed rag-prose ${ech.isError ? 'text-red-400' : 'text-gray-300'}`}>
                    {ech.bot === null ? (
                      <div className='flex items-center gap-2 py-2 text-xs text-gray-500'>
                        <div className='flex gap-1.5'>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.3s]'></span>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce [animation-delay:-0.15s]'></span>
                          <span className='w-1.5 h-1.5 bg-[#d98c4a] rounded-full animate-bounce'></span>
                        </div>
                        <span>Searching documents...</span>
                      </div>
                    ) : (
                      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                        {sanitizeMarkdown(ech.bot)}
                      </ReactMarkdown>
                    )}
                  </div>

                  {ech.bot !== null && !ech.isError && (
                    <div className='flex flex-wrap items-center justify-between gap-2 mt-3 pt-2 border-t border-[#181B23]'>
                      <div className='flex flex-wrap justify-start gap-1.5'>
                        {ech.source?.map((source, idx) => (
                          <div key={idx} className='flex items-center gap-1.5 bg-[#151821] border border-[#262B36] px-2.5 py-1 rounded-lg'>
                            <img src={docImage} alt="" className="h-3.5 w-3.5 shrink-0 opacity-80" />
                            <span className='text-gray-200 text-[11px] font-medium max-w-[160px] truncate'>{source.file}</span>
                            <span className='text-gray-500 text-[11px]'>p.{source.page}</span>
                            {typeof source.score === 'number' && source.score > 0 && (
                              <span className='text-[#d98c4a] text-[10px] font-medium bg-[#d98c4a]/10 px-1.5 py-0.5 rounded'>
                                {Math.round(source.score * 100)}%
                              </span>
                            )}
                          </div>
                        ))}
                      </div>
                      <button
                        type='button'
                        onClick={() => handleCopyResponse(ech.id, ech.bot)}
                        className='text-[11px] text-gray-500 hover:text-gray-200 px-2 py-1 rounded-md hover:bg-[#1A1E28] transition-colors cursor-pointer shrink-0'
                        title='Copy answer'
                      >
                        {copiedId === ech.id ? 'Copied' : 'Copy'}
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))}
            <div ref={chatEndRef} />
          </div>
        )}

        {!uploading && loadingMessages && (
          <div className='flex-1 flex justify-center items-center w-full px-6' style={{paddingBottom: `calc(80px + ${inputBarBottom}px)`}}>
            <div className='flex gap-1.5'>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.3s]'></span>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.15s]'></span>
              <span className='w-2 h-2 bg-gray-500 rounded-full animate-bounce'></span>
            </div>
          </div>
        )}

        {!uploading && !loadingMessages && visibleHistory.length === 0 && (
          <div className='flex-1 flex flex-col justify-center items-center w-full px-6 text-center' style={{paddingBottom: `calc(80px + ${inputBarBottom}px)`}}>
            {chatInfo.has_documents && chatInfo.files?.length > 0 ? (
              <>
                <span className='text-[11px] font-medium tracking-wider uppercase text-[#d98c4a] bg-[#d98c4a]/10 border border-[#d98c4a]/25 px-3 py-1 rounded-full mb-4'>
                  Documents ready
                </span>
                <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-2'>Ask anything about your docs</h2>
                <p className='text-xs sm:text-sm max-w-md text-gray-500 mb-5 truncate'>
                  Grounded in: <span className='text-gray-300'>{chatInfo.files.join(', ')}</span>
                </p>
                <div className='flex flex-wrap justify-center gap-2 max-w-xl'>
                  {STARTER_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type='button'
                      onClick={() => sendMsg(prompt)}
                      className='text-xs text-gray-300 hover:text-white bg-[#14171F] hover:bg-[#1B1F29] border border-[#262B36] hover:border-[#d98c4a]/50 rounded-xl px-3.5 py-2 transition-colors cursor-pointer'
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </>
            ) : (
              <>
                <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-3'>Ask your document anything</h2>
                <p className='text-sm max-w-sm sm:max-w-md font-normal tracking-wide text-gray-500 mb-5'>
                  Attach one or more PDFs, then ask questions. Answers are grounded strictly in your uploaded documents with page citations.
                </p>
                <button
                  type='button'
                  onClick={() => fileInputRef.current?.click()}
                  className='text-xs font-medium text-[#0B0D11] bg-[#d98c4a] hover:bg-[#c97d3c] rounded-xl px-4 py-2.5 transition-colors cursor-pointer'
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
            <h2 className='text-lg sm:text-xl text-[#e9e9e9] font-medium mb-2'>Uploading files...</h2>
            <p className='text-sm font-normal tracking-wide text-gray-500'>Please wait while we process your documents.</p>
          </div>
        )}
        
        {/* Footer input — sticky at bottom of chat area, centered within content */}
        <div
          ref={inputBarRef}
          className='flex w-full justify-center px-4 sm:px-6 bg-[#0B0D11] shrink-0'
          style={{
            paddingTop: '10px',
            paddingBottom: `calc(10px + env(safe-area-inset-bottom))`,
            marginBottom: inputBarBottom > 0 ? inputBarBottom : 0,
            transition: 'margin-bottom 0.05s ease-out',
          }}
        >
          <div className='flex items-center gap-2 w-full max-w-3xl bg-[#171A21] border border-[#2A2E38] rounded-2xl px-4 py-1 shadow-xl transition-colors focus-within:border-[#3A3E48]'>
            <input
              id='inputBox'
              type="text"
              disabled={uploading || sending}
              className='flex-1 bg-transparent outline-none text-gray-200 text-sm placeholder-gray-500 py-2.5 leading-normal min-w-0 disabled:opacity-50'
              placeholder={chatInfo.has_documents ? 'Ask a question about your documents...' : 'Attach a PDF above to start chatting...'}
              onChange={(e)=> setUserquery(e.target.value)}
              value={userQuery}
              onKeyDown={(e)=> e.key === 'Enter' && !uploading && !sending && userQuery.trim() && sendMsg(userQuery)}
            />
            <button
              id='sendBtn'
              disabled={uploading || sending || !userQuery.trim()}
              className='bg-[#d98c4a] text-[#0B0D11] disabled:bg-[#2a2d35] disabled:text-gray-500 disabled:cursor-not-allowed w-8 h-8 rounded-lg flex items-center justify-center cursor-pointer transition-colors shrink-0'
              onClick={()=> !uploading && !sending && userQuery.trim() && sendMsg(userQuery)}
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M12 19V5M5 12l7-7 7 7" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
          </div>
        </div>
      </div>

    </div>
  )
}

export default Chat