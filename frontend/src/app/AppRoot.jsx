import Faq from "../demo/Faq.jsx";
import Footer from "../demo/Footer.jsx";
import { Icon } from "../demo/ui.jsx";
import Category from "./Category.jsx";
import Confirm from "./Confirm.jsx";
import Contact from "./Contact.jsx";
import FileDrawer from "./FileDrawer.jsx";
import Header from "./Header.jsx";
import Home from "./Home.jsx";
import Login from "./Login.jsx";
import Search from "./Search.jsx";
import Technical from "./Technical.jsx";
import Users from "./Users.jsx";
import { useApp } from "./useApp.js";

function Toast({ toast }) {
  if (!toast) return null;
  return <div className="toast" role="status"><Icon name="check" size={15} /> {toast}</div>;
}

function ExamLocked({ settings, actions }) {
  const done = settings?.required_completed ?? 0;
  const total = settings?.required_total ?? 0;
  return (
    <div className="category">
      <button type="button" className="back-link" onClick={() => actions.go("home")}>
        <Icon name="back" size={15} /> All materials
      </button>
      <div className="restricted-banner">
        <Icon name="lock" size={15} /> The certification exam opens once all your required reading is
        completed ({done}/{total}) and the exam window is open.
      </div>
    </div>
  );
}

function CurrentRoute({ app }) {
  const { route, tracks, filesByTrack, loadingFiles, tracksError, settings, user, actions } = app;

  if (route.name === "category") {
    const track = tracks.find((t) => t.id === route.trackId);
    if (!track) return <p className="muted">Loading…</p>;
    // A Student can never see the Technical Section's file list — the folder
    // exists for them, but only as the locked "request access" page.
    if (track.slug === "technical-section" && user.role === "student") {
      return <Technical actions={actions} />;
    }
    // The exam library stays locked until the learner has finished their
    // required reading (the API hides its files too; this explains why).
    if (track.id === settings?.exam_track && user.role !== "editor" && !settings?.exam_unlocked) {
      return <ExamLocked settings={settings} actions={actions} />;
    }
    return (
      <Category
        track={track}
        files={filesByTrack[track.id]}
        loadingFiles={loadingFiles}
        role={user.role}
        actions={actions}
      />
    );
  }

  switch (route.name) {
    case "technical": return <Technical actions={actions} />;
    case "search": return <Search query={route.query} tracks={tracks} filesByTrack={filesByTrack} actions={actions} />;
    case "faq": return <Faq />;
    case "contact": return <Contact />;
    case "users":
      // Editors only — anyone else falls back home.
      return user.role === "editor"
        ? <Users currentUser={user} actions={actions} />
        : <Home tracks={tracks} tracksError={tracksError} role={user.role} settings={settings} actions={actions} />;
    default: return <Home tracks={tracks} tracksError={tracksError} role={user.role} settings={settings} actions={actions} />;
  }
}

export default function AppRoot() {
  const app = useApp();
  const { user, authError, authBusy, tracks, modal, confirm, toast, route, actions } = app;

  if (!user) {
    return <Login actions={actions} authError={authError} authBusy={authBusy} />;
  }

  return (
    <div className="app">
      <Header user={user} route={route} actions={actions} />
      <main className="app-main">
        <div className="app-container">
          <CurrentRoute app={app} />
        </div>
      </main>
      <Footer />
      {modal && <FileDrawer modal={modal} tracks={tracks} actions={actions} />}
      {confirm && <Confirm confirm={confirm} actions={actions} />}
      <Toast toast={toast} />
    </div>
  );
}
