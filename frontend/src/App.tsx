import React, { useEffect, useState } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import Login from './pages/Login';
import Signup from './pages/Signup';
import Dashboard from './pages/Dashboard';
import Home from './pages/Home';
import Client from './pages/Client';
import Chef from './pages/Chef';
import { SESSION_EXPIRED_EVENT, clearToken, getToken } from './lib/api';

const App: React.FC = () => {
  const [isAuthenticated, setIsAuthenticated] = useState(() => !!getToken());

  useEffect(() => {
    const onExpired = () => setIsAuthenticated(false);
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, []);

  const handleLogout = () => {
    clearToken();
    setIsAuthenticated(false);
  };

  const guarded = (page: React.ReactElement) =>
    isAuthenticated ? page : <Navigate to="/login" replace />;

  return (
    <Router>
      <Routes>
        <Route path="/" element={<Home isAuthenticated={isAuthenticated} />} />
        <Route path="/login" element={<Login setIsAuthenticated={setIsAuthenticated} />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/client" element={guarded(<Client />)} />
        <Route path="/chef" element={guarded(<Chef />)} />
        <Route path="/dashboard" element={guarded(<Dashboard handleLogout={handleLogout} />)} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Router>
  );
};

export default App;
