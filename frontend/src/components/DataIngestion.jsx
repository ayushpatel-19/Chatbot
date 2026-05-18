import React, { useEffect, useRef, useState } from 'react'
import { CheckCircle, FileText, Loader, Tag, Upload, X } from 'lucide-react'
import toast from 'react-hot-toast'
import api, { uploadWithProgress } from '../services/api'
import '../styles/DataIngestion.css'

const ACCEPT = '.csv,.tsv,.xlsx,.xls,.xlsm,.json,.jsonl,.xml,.yaml,.yml,.parquet,.pdf,.docx,.doc,.pptx,.ppt,.txt,.log,.md,.mdx'

export default function DataIngestion({ onSuccess }) {
  const [isDragOver, setIsDragOver] = useState(false)
  const [file, setFile] = useState(null)
  const [tags, setTags] = useState({
    source_name: '',
    tag_year: '',
    tag_scope: '',
    tag_status: 'active',
    tag_description: '',
  })
  const [uploading, setUploading] = useState(false)
  const [uploadId, setUploadId] = useState(null)
  const [progress, setProgress] = useState(null)
  const [result, setResult] = useState(null)
  const fileRef = useRef()
  const pollRef = useRef(null)

  useEffect(() => {
    if (!uploadId) return
    let abortController = null

    pollRef.current = setInterval(async () => {
      if (abortController) abortController.abort()
      abortController = new AbortController()

      try {
        const progressResponse = await api.get(`/ingestion/progress/${uploadId}`, {
          signal: abortController.signal,
          timeout: 10_000,
        })
        setProgress(progressResponse.data)

        if (
          progressResponse.data.progress === 0 &&
          progressResponse.data.message &&
          progressResponse.data.message !== 'Starting...'
        ) {
          clearInterval(pollRef.current)
          setResult({ error: progressResponse.data.message })
          setUploading(false)
          return
        }

        if (progressResponse.data.progress >= 100) {
          clearInterval(pollRef.current)
          const resultResponse = await api.get(`/ingestion/result/${uploadId}`, { timeout: 10_000 })
          setResult(resultResponse.data)
          setUploading(false)

          if (resultResponse.data.status === 'success') {
            toast.success(`${(resultResponse.data.records_ingested || 0).toLocaleString()} records ingested`)
            onSuccess?.()
          }
        }
      } catch (err) {
        if (err.name === 'CanceledError' || err.code === 'ERR_CANCELED') return
        clearInterval(pollRef.current)
        setUploading(false)
      }
    }, 800)

    return () => {
      clearInterval(pollRef.current)
      if (abortController) abortController.abort()
    }
  }, [uploadId, onSuccess])

  const pickFile = (nextFile) => {
    if (!nextFile) return
    setFile(nextFile)
    setResult(null)
    setProgress(null)
    setUploadId(null)
    setTags((current) => ({
      ...current,
      source_name: current.source_name || nextFile.name.replace(/\.[^.]+$/, ''),
    }))
  }

  const handleUpload = async () => {
    if (!file) {
      toast.error('Please select a file first')
      return
    }

    setUploading(true)
    setResult(null)
    setProgress(null)

    try {
      const form = new FormData()
      form.append('file', file)
      Object.entries(tags).forEach(([key, value]) => {
        if (value) form.append(key, value)
      })

      setProgress({ progress: 0, message: 'Uploading file...' })

      const response = await uploadWithProgress('/ingestion/upload', form, (percent, loaded, total) => {
        const mbLoaded = (loaded / 1048576).toFixed(1)
        const mbTotal = (total / 1048576).toFixed(1)
        setProgress({
          progress: Math.min(percent, 99),
          message: `Uploading: ${mbLoaded}MB / ${mbTotal}MB (${percent}%)`,
        })
      })

      setProgress({ progress: 5, message: 'File uploaded, starting ingestion...' })
      setUploadId(response.data.upload_id)
    } catch (err) {
      const message = err.response?.data?.detail || err.message || 'Upload failed'

      if (err.code === 'ECONNABORTED' || message.includes('timeout')) {
        toast.error('Upload timeout - file too large or slow connection. Try a smaller file.')
      } else if (err.message?.includes('Network Error')) {
        toast.error('Network error - is the backend running on port 8000?')
      } else {
        toast.error(message)
      }

      setResult({ error: message })
      setUploading(false)
      setProgress(null)
    }
  }

  const resetFile = () => {
    setFile(null)
    setResult(null)
    setProgress(null)
    setUploadId(null)
    setUploading(false)
    setTags({
      source_name: '',
      tag_year: '',
      tag_scope: '',
      tag_status: 'active',
      tag_description: '',
    })
    clearInterval(pollRef.current)
  }

  const gradeColor = (grade) => ({ A: '#10b981', B: '#3b82f6', C: '#f59e0b', D: '#ef4444' }[grade] || '#6b7280')

  return (
    <div className="data-ingestion">
      <div className="page-header">
        <h2>Ingest Your Data Universe</h2>
        <p>Upload files, enrich them with metadata, and index them into your cognitive neural engine.</p>
      </div>

      <div
        className={`ingest-dropzone ${isDragOver ? 'dragover' : ''} ${file ? 'has-file' : ''}`}
        onDragOver={(event) => {
          event.preventDefault()
          setIsDragOver(true)
        }}
        onDragLeave={() => setIsDragOver(false)}
        onDrop={(event) => {
          event.preventDefault()
          setIsDragOver(false)
          pickFile(event.dataTransfer.files?.[0])
        }}
        onClick={() => !file && fileRef.current?.click()}
      >
        <input ref={fileRef} type="file" accept={ACCEPT} hidden onChange={(event) => pickFile(event.target.files?.[0])} />

        {file ? (
          <div className="ingest-file-info">
            <div className="ingest-file-icon">
              <FileText size={22} />
            </div>
            <div className="ingest-file-summary">
              <div className="ingest-file-name">{file.name}</div>
              <div className="ingest-file-meta">
                {file.size > 1048576 ? `${(file.size / 1048576).toFixed(1)} MB` : `${(file.size / 1024).toFixed(1)} KB`}
                {' · '}
                <button
                  className="ingest-link-button"
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation()
                    fileRef.current?.click()
                  }}
                >
                  Change file
                </button>
              </div>
            </div>
            <button
              className="ingest-icon-button"
              type="button"
              aria-label="Clear selected file"
              onClick={(event) => {
                event.stopPropagation()
                resetFile()
              }}
            >
              <X size={18} />
            </button>
          </div>
        ) : (
          <>
            <div className="ingest-dropzone-icon">
              <Upload size={24} />
            </div>
            <h3>Drop your file here, or click to browse</h3>
            <p>CSV, Excel, JSON, PDF, Word, PowerPoint, Parquet, TXT, XML, YAML, and Markdown</p>
          </>
        )}
      </div>

      {file && (
        <div className="ingest-tags">
          <div className="ingest-tags-header">
            <Tag size={13} />
            Dataset Tags
            <span className="tag-hint">helps AI pick the right dataset when you have multiple</span>
          </div>
          <div className="ingest-tags-grid">
            <Field label="Dataset Name *">
              <input
                className="ingest-input"
                value={tags.source_name}
                onChange={(event) => setTags((current) => ({ ...current, source_name: event.target.value }))}
                placeholder="e.g. sales_2024"
              />
            </Field>
            <Field label="Year / Period">
              <input
                className="ingest-input"
                value={tags.tag_year}
                onChange={(event) => setTags((current) => ({ ...current, tag_year: event.target.value }))}
                placeholder="e.g. 2024, Q1"
              />
            </Field>
            <Field label="Scope">
              <input
                className="ingest-input"
                value={tags.tag_scope}
                onChange={(event) => setTags((current) => ({ ...current, tag_scope: event.target.value }))}
                placeholder="e.g. North Region"
              />
            </Field>
            <Field label="Status">
              <select
                className="ingest-input"
                value={tags.tag_status}
                onChange={(event) => setTags((current) => ({ ...current, tag_status: event.target.value }))}
              >
                <option value="active">Active - use by default</option>
                <option value="archive">Archive - historical only</option>
                <option value="test">Test - exclude from production</option>
              </select>
            </Field>
            <div className="ingest-field-full">
              <Field label="Description">
                <input
                  className="ingest-input"
                  value={tags.tag_description}
                  onChange={(event) => setTags((current) => ({ ...current, tag_description: event.target.value }))}
                  placeholder="What does this data contain?"
                />
              </Field>
            </div>
          </div>
        </div>
      )}

      {progress && progress.progress > 0 && progress.progress < 100 && <ProgressBar progress={progress} />}

      {file && (
        <button className="ingest-btn-primary" type="button" onClick={handleUpload} disabled={uploading}>
          {uploading ? (
            <>
              <Loader size={15} className="ingest-spin" /> Analysing & Ingesting...
            </>
          ) : (
            'Upload & Ingest'
          )}
        </button>
      )}

      <ResultPanel result={result} gradeColor={gradeColor} />
    </div>
  )
}

function Field({ label, children }) {
  return (
    <label>
      <span className="ingest-label">{label}</span>
      {children}
    </label>
  )
}

function ProgressBar({ progress }) {
  const isUploading = progress.message?.toLowerCase().includes('upload')
  const isProcessing = progress.progress > 5 && progress.progress < 100

  return (
    <div className="ingest-progress">
      <div className="ingest-progress-header">
        <div className="ingest-progress-message">
          {isUploading && <span className="ingest-progress-pulse" />}
          <span>{progress.message}</span>
        </div>
        <strong>{progress.progress}%</strong>
      </div>
      <div className="ingest-progress-track">
        <div className="ingest-progress-fill" style={{ width: `${progress.progress}%` }} />
        {isProcessing && <div className="ingest-progress-shimmer" />}
      </div>
      {isProcessing && (
        <div className="ingest-progress-stages">
          <span className={progress.progress > 10 ? 'active' : ''}>File parsed</span>
          <span className={progress.progress > 30 ? 'active' : ''}>Schema analyzed</span>
          <span className={progress.progress > 60 ? 'active' : ''}>Vectors generated</span>
          <span className={progress.progress > 90 ? 'active' : ''}>Data indexed</span>
        </div>
      )}
    </div>
  )
}

function ResultPanel({ result, gradeColor }) {
  if (!result) return null

  if (result.error) {
    return (
      <div className="ingest-result-error">
        <div>Ingestion Failed</div>
        <pre>{result.error}</pre>
      </div>
    )
  }

  if (result.status !== 'success') return null

  return (
    <div className="ingest-result">
      <div className="ingest-result-header">
        <div>
          <div className="ingest-result-title">
            <CheckCircle size={17} />
            <span>{result.source_name}</span>
            {result.domain && <span className="ingest-domain-pill">{result.domain}</span>}
          </div>
          <div className="ingest-result-meta">
            {(result.records_ingested || 0).toLocaleString()} records
            {result.columns?.length ? ` x ${result.columns.length} columns` : ''}
            {result.source_type ? ` · ${result.source_type}` : ''}
          </div>
        </div>
        {result.quality && (
          <div
            className="ingest-quality"
            style={{
              background: `${gradeColor(result.quality.grade)}22`,
              borderColor: `${gradeColor(result.quality.grade)}55`,
              color: gradeColor(result.quality.grade),
            }}
          >
            <div>{result.quality.grade}</div>
            <span>Quality</span>
            <strong>{result.quality.score?.toFixed(0)}%</strong>
          </div>
        )}
      </div>

      {result.quality?.issues?.length > 0 && (
        <div className="ingest-quality-issues">
          {result.quality.issues.map((issue, index) => (
            <div key={`${issue.message}-${index}`} className={issue.level === 'error' ? 'error' : 'warning'}>
              <strong>{issue.message}</strong> - {issue.action}
            </div>
          ))}
        </div>
      )}

      {result.columns?.length > 0 && (
        <div>
          <div className="ingest-columns-title">Columns ({result.columns.length}):</div>
          <div className="ingest-columns">
            {result.columns.map((column) => (
              <span key={column}>{column}</span>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
