import '@fontsource-variable/newsreader';
import '@fontsource-variable/inter';
import '@fontsource-variable/noto-sans-devanagari';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { ModelUsagePage } from './components/ModelUsagePage';
import './styles.css';

const container = document.getElementById('root');
if (!container) throw new Error('Root container missing');

const page = window.location.pathname === '/dashboard' ? <ModelUsagePage /> : <App />;

createRoot(container).render(<StrictMode>{page}</StrictMode>);
