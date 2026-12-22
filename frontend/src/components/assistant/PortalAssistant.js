import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box,
  Chip,
  Fab,
  IconButton,
  InputBase,
  Paper,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material';
import ChatIcon from '@mui/icons-material/Chat';
import CloseIcon from '@mui/icons-material/Close';
import SendIcon from '@mui/icons-material/Send';
import api from '../../api/axios';

const GREETING = {
  from: 'bot',
  text: 'Hi! Ask me about the portal: stock, who has a device, employees, licences, warranty, tickets or onboarding.',
  items: [],
};

function Message({ message, onAsk, onOpen }) {
  const mine = message.from === 'me';
  return (
    <Box sx={{ display: 'flex', justifyContent: mine ? 'flex-end' : 'flex-start', mb: 1 }}>
      <Box
        sx={{
          maxWidth: '88%',
          px: 1.5,
          py: 1,
          borderRadius: 2,
          bgcolor: mine ? 'primary.main' : 'grey.100',
          color: mine ? 'primary.contrastText' : 'text.primary',
        }}
      >
        <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }}>{message.text}</Typography>
        {message.items?.length > 0 && (
          <Stack spacing={0.5} sx={{ mt: 1 }}>
            {message.items.map((item, index) => (
              item.link ? (
                <Box
                  key={`${item.label}-${index}`}
                  onClick={() => onOpen(item.link)}
                  sx={{ cursor: 'pointer', '&:hover .label': { textDecoration: 'underline' } }}
                >
                  <Typography variant="body2" className="label" sx={{ color: 'primary.main', fontWeight: 600 }} component="span">
                    {item.label}
                  </Typography>
                  {item.detail && (
                    <Typography variant="caption" sx={{ color: 'text.secondary' }} component="span"> — {item.detail}</Typography>
                  )}
                </Box>
              ) : item.detail ? (
                <Typography key={`${item.label}-${index}`} variant="body2">
                  {item.label}
                  <Typography variant="caption" sx={{ color: 'text.secondary' }} component="span"> — {item.detail}</Typography>
                </Typography>
              ) : (
                <Chip
                  key={`${item.label}-${index}`}
                  label={item.label}
                  size="small"
                  variant="outlined"
                  onClick={() => onAsk(item.label)}
                  sx={{ alignSelf: 'flex-start', height: 'auto', '& .MuiChip-label': { whiteSpace: 'normal', py: 0.5 } }}
                />
              )
            ))}
          </Stack>
        )}
      </Box>
    </Box>
  );
}

function PortalAssistant() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState([GREETING]);
  const [examples, setExamples] = useState([]);
  const [question, setQuestion] = useState('');
  const [asking, setAsking] = useState(false);
  const scrollRef = useRef(null);

  useEffect(() => {
    if (!open || examples.length) return;
    api.get('/assistant/ask/').then(({ data }) => setExamples(data.examples || [])).catch(() => setExamples([]));
  }, [open, examples.length]);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages, open]);

  const ask = async (text) => {
    const value = (text ?? question).trim();
    if (!value || asking) return;
    setQuestion('');
    setMessages((current) => [...current, { from: 'me', text: value, items: [] }]);
    setAsking(true);
    try {
      const { data } = await api.post('/assistant/ask/', { question: value });
      setMessages((current) => [...current, { from: 'bot', text: data.text, items: data.items || [] }]);
    } catch {
      setMessages((current) => [...current, { from: 'bot', text: 'Sorry, something went wrong. Try again.', items: [] }]);
    } finally {
      setAsking(false);
    }
  };

  const openLink = (link) => {
    navigate(link);
  };

  return (
    <>
      {!open && (
        <Tooltip title="Ask the portal assistant">
          <Fab color="primary" onClick={() => setOpen(true)} sx={{ position: 'fixed', right: 24, bottom: 24, zIndex: 1300 }}>
            <ChatIcon />
          </Fab>
        </Tooltip>
      )}
      {open && (
        <Paper
          elevation={8}
          sx={{
            position: 'fixed',
            right: { xs: 8, sm: 24 },
            bottom: { xs: 8, sm: 24 },
            width: { xs: 'calc(100vw - 16px)', sm: 380 },
            height: { xs: '70vh', sm: 520 },
            zIndex: 1300,
            display: 'flex',
            flexDirection: 'column',
            borderRadius: 3,
            overflow: 'hidden',
          }}
        >
          <Stack direction="row" sx={{ alignItems: 'center', px: 2, py: 1.25, bgcolor: 'primary.main', color: 'primary.contrastText' }}>
            <ChatIcon fontSize="small" sx={{ mr: 1 }} />
            <Typography variant="subtitle2" sx={{ fontWeight: 700, flex: 1 }}>Portal Assistant</Typography>
            <IconButton size="small" onClick={() => setOpen(false)} sx={{ color: 'inherit' }}>
              <CloseIcon fontSize="small" />
            </IconButton>
          </Stack>

          <Box ref={scrollRef} sx={{ flex: 1, overflowY: 'auto', p: 1.5 }}>
            {messages.map((message, index) => (
              <Message key={index} message={message} onAsk={ask} onOpen={openLink} />
            ))}
            {messages.length === 1 && examples.length > 0 && (
              <Stack direction="row" sx={{ flexWrap: 'wrap', gap: 0.75, mt: 1 }}>
                {examples.slice(0, 6).map((example) => (
                  <Chip key={example} label={example} size="small" variant="outlined" onClick={() => ask(example)} />
                ))}
              </Stack>
            )}
            {asking && <Typography variant="caption" sx={{ color: 'text.secondary' }}>Looking that up…</Typography>}
          </Box>

          <Stack
            component="form"
            direction="row"
            onSubmit={(event) => { event.preventDefault(); ask(); }}
            sx={{ alignItems: 'center', borderTop: 1, borderColor: 'divider', px: 1.5, py: 1 }}
          >
            <InputBase
              autoFocus
              fullWidth
              placeholder="e.g. How many laptops are in stock?"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              slotProps={{ input: { maxLength: 500 } }}
            />
            <IconButton type="submit" color="primary" disabled={!question.trim() || asking}>
              <SendIcon />
            </IconButton>
          </Stack>
        </Paper>
      )}
    </>
  );
}

export default PortalAssistant;
