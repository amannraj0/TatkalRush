import { lazy, Suspense } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Shell } from "./Shell";
import { AuthProvider, ToastProvider } from "./ui";
import Home from "./pages/Home";
import Results from "./pages/Results";
import { Account, Login, NotFound, Pnr, TrainSchedule, Trips } from "./pages/Misc";

const Book = lazy(() => import("./pages/Book"));
const Pay = lazy(() => import("./pages/Pay"));
const Ticket = lazy(() => import("./pages/Ticket"));
const RushLab = lazy(() => import("./pages/RushLab"));
const Admin = lazy(() => import("./pages/Ops").then((m) => ({ default: m.Admin })));
const WaitingRoom = lazy(() => import("./pages/Ops").then((m) => ({ default: m.WaitingRoom })));
const HowItWorks = lazy(() => import("./pages/Ops").then((m) => ({ default: m.HowItWorks })));

export default function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <Shell>
            <Suspense fallback={<div className="wrap" style={{ padding: 40 }}><div className="skeleton" /></div>}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/search" element={<Results />} />
                <Route path="/book/:run" element={<Book />} />
                <Route path="/pay/:id" element={<Pay />} />
                <Route path="/ticket/:id" element={<Ticket />} />
                <Route path="/trips" element={<Trips />} />
                <Route path="/pnr" element={<Pnr />} />
                <Route path="/train/:number" element={<TrainSchedule />} />
                <Route path="/rush-lab" element={<RushLab />} />
                <Route path="/admin" element={<Admin />} />
                <Route path="/waiting-room" element={<WaitingRoom />} />
                <Route path="/how-it-works" element={<HowItWorks />} />
                <Route path="/account" element={<Account />} />
                <Route path="/login" element={<Login mode="login" />} />
                <Route path="/signup" element={<Login mode="signup" />} />
                <Route path="*" element={<NotFound />} />
              </Routes>
            </Suspense>
          </Shell>
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  );
}
