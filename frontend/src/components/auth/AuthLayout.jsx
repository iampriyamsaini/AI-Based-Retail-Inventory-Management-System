
import React from 'react';
import { CircleAlert } from 'lucide-react';
import '../../pages/Auth.css';

export const AuthBrand = () => (
    <div className="st-brand">
        <svg width="38" height="38" viewBox="0 0 40 40" aria-hidden="true">
            <defs>
                <linearGradient id="stockLogo" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0" stopColor="#34d399" />
                    <stop offset="1" stopColor="#0f766e" />
                </linearGradient>
            </defs>
            <rect width="40" height="40" rx="11" fill="url(#stockLogo)" />
            <path d="M20 9l9 5v10l-9 5-9-5V14z" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinejoin="round" />
            <path d="M11 14l9 5 9-5M20 19v10" stroke="#fff" strokeWidth="2.2" fill="none" />
        </svg>
        <span>Stockify<em>AI</em></span>
    </div>
);

const StoreIllustration = () => {
    const colors = ['#10b981', '#14b8a6', '#22d3ee', '#f1f5f9', '#f59e0b', '#fb7185', '#34d399', '#0ea5a4'];

    return (
        <svg className="st-scene" viewBox="0 0 620 500" role="img" aria-label="Isometric retail grocery store illustration">
            <defs>
                <linearGradient id="floor" x1="0" y1="0" x2="1" y2="1">
                    <stop stopColor="#17616a" />
                    <stop offset="1" stopColor="#0b3447" />
                </linearGradient>
                <filter id="shadow">
                    <feGaussianBlur stdDeviation="8" />
                </filter>
            </defs>

            <ellipse cx="310" cy="415" rx="245" ry="38" fill="#020d18" opacity=".32" filter="url(#shadow)" />
            <polygon points="310,55 555,190 310,330 65,190" fill="url(#floor)" stroke="#34d399" strokeOpacity=".55" strokeWidth="2" />

            <g stroke="#ffffff" strokeOpacity=".12" fill="none">
                <path d="M105 212L350 77M145 235L390 100M185 258L430 123M225 281L470 146M265 304L510 169" />
                <path d="M105 168L350 303M145 146L390 281M185 124L430 259M225 102L470 237" />
            </g>

            {[0, 1, 2].map(s => (
                <g key={s} transform={`translate(${178 + s * 100} ${118 - s * 27})`}>
                    <polygon points="0,0 70,-38 70,75 0,113" fill="#14354b" stroke="#8fdde0" strokeOpacity=".6" />
                    {[0, 1, 2].map(r => (
                        <g key={r}>
                            <path d={`M0 ${25 + r * 28}L70 ${-13 + r * 28}`} stroke="#8fdde0" strokeWidth="3" />
                            {[0, 1, 2, 3].map(i => (
                                <path key={i} d={`M${8 + i * 15} ${13 + r * 28 - i * 8}l8 -5v15l-8 5z`} fill={colors[(i + r + s) % colors.length]} />
                            ))}
                        </g>
                    ))}
                </g>
            ))}

            <g transform="translate(90 180)">
                <polygon points="0,0 85,46 85,174 0,128" fill="#173a50" stroke="#8fdde0" strokeOpacity=".65" />
                {[0, 1, 2].map(r => (
                    <g key={r}>
                        <path d={`M0 ${36 + r * 40}l85 46`} stroke="#8fdde0" strokeWidth="4" />
                        {[0, 1, 2, 3].map(i => (
                            <path key={i} d={`M${9 + i * 18} ${17 + r * 40 + i * 10}l10 6v19l-10 -6z`} fill={colors[(i + r + 2) % colors.length]} />
                        ))}
                    </g>
                ))}
            </g>

            <g>
                <polygon points="190,340 235,315 280,340 235,366" fill="#d7a366" />
                <polygon points="190,340 235,366 235,410 190,384" fill="#a96f43" />
                <polygon points="235,366 280,340 280,384 235,410" fill="#c18b54" />
                <polygon points="255,320 295,297 335,320 295,344" fill="#e0b477" />
                <polygon points="255,320 295,344 295,383 255,359" fill="#a96f43" />
                <polygon points="295,344 335,320 335,359 295,383" fill="#c18b54" />
            </g>

            <g>
                <polygon points="365,295 430,258 500,297 435,335" fill="#e5f1f0" />
                <polygon points="365,295 435,335 435,385 365,345" fill="#b7d4d2" />
                <polygon points="435,335 500,297 500,347 435,385" fill="#0b2234" />
                <rect x="405" y="277" width="31" height="20" rx="3" fill="#22d3ee" transform="rotate(-30 405 277)" />
                <path d="M455 270l27 15" stroke="#6ee7b7" strokeWidth="5" strokeLinecap="round" />
            </g>
        </svg>
    );
};

export const AuthPreview = () => (
    <section className="st-left">
        <div>
            <h1>Take Control of Your Inventory.</h1>
            <p className="st-lead">
                Manage stock, track sales and make smarter business decisions with AI-powered insights.
            </p>
        </div>

        <div className="st-stage">
            <StoreIllustration />

            <div className="st-card st-c1">
                <div className="st-k"><span className="st-ic">▦</span>Total Products</div>
                <div className="st-number">1,248</div>
                <div className="st-seg"><i /><i /><i /></div>
                <div className="st-legend"><span>In stock</span><span>Low</span><span>Out</span></div>
            </div>

            <div className="st-card st-c2">
                <div className="st-k"><span className="st-ic">↗</span>Today’s Sales</div>
                <div className="st-number">₹24,850</div>
                <div><b className="st-up">▲ 12.4%</b> vs yesterday</div>
                <svg viewBox="0 0 160 45" className="st-chart">
                    <path d="M0 38C18 34 28 20 48 25S78 9 98 14s30-10 62-5" fill="none" stroke="#67e8f9" strokeWidth="2.5" />
                </svg>
            </div>

            <div className="st-card st-c3">
                <div className="st-k"><span className="st-ic st-yellow">!</span>Low Stock Alerts</div>
                <div className="st-number">08</div>
                <div>Items below reorder level</div>
                <span className="st-pill">Reorder suggested</span>
            </div>

            <div className="st-card st-c4">
                <div className="st-k"><span className="st-ic">✧</span>AI Demand Forecast</div>
                <div className="st-number st-up">+18%</div>
                <div>Expected demand, next 7 days</div>
                <svg viewBox="0 0 160 40" className="st-chart">
                    <path d="M0 32L24 28 48 30 72 20 96 22 124 12 160 5" fill="none" stroke="#6ee7b7" strokeWidth="2.5" strokeDasharray="5 4" />
                </svg>
            </div>
        </div>

        <div className="st-features">
            <div><span className="st-feature-icon">▥</span>Smart Inventory Tracking</div>
            <div><span className="st-feature-icon">✧</span>AI-Powered Demand Forecasting</div>
            <div><span className="st-feature-icon">▤</span>Real-Time Sales Analytics</div>
        </div>
    </section>
);

export const AuthField = ({ label, id, invalid, message, children }) => (
    <div className="st-field">
        <label
            htmlFor={id}
            className={invalid ? 'st-label-error' : ''}
        >
            {label}
        </label>

        <div className={`st-input ${invalid ? 'st-invalid' : ''}`}>
            {children}
        </div>

        {message && (
            <div className="st-message st-error" role="alert">
                <span className="st-error-icon" aria-hidden="true">!</span>
                <span>{message}</span>
            </div>
        )}
    </div>
);

export const AuthLayout = ({ children }) => (
    <div className="st-auth">
        <AuthPreview />
        <section className="st-right">
            {children}
        </section>
    </div>
);
