package com.example.sora;

import android.content.Context;
import android.content.ContextWrapper;
import android.graphics.Rect;
import android.util.AttributeSet;
import android.view.ActionMode;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;

import com.getcapacitor.CapacitorWebView;

public class SoraWebView extends CapacitorWebView {
    private static final int READER_HIGHLIGHT_MENU_ID = 0x534f5241;

    public SoraWebView(Context context, AttributeSet attrs) {
        super(context, attrs);
    }

    @Override
    public ActionMode startActionMode(ActionMode.Callback callback) {
        return super.startActionMode(wrapReaderCallback(callback));
    }

    @Override
    public ActionMode startActionMode(ActionMode.Callback callback, int type) {
        return super.startActionMode(wrapReaderCallback(callback), type);
    }

    private ActionMode.Callback wrapReaderCallback(ActionMode.Callback callback) {
        MainActivity activity = findMainActivity(getContext());
        if (activity == null || !activity.areReaderSelectionActionsEnabled() || callback instanceof ReaderActionModeCallback) {
            return callback;
        }
        return new ReaderActionModeCallback(callback, activity);
    }

    private static MainActivity findMainActivity(Context context) {
        Context current = context;
        while (current instanceof ContextWrapper) {
            if (current instanceof MainActivity) return (MainActivity) current;
            Context next = ((ContextWrapper) current).getBaseContext();
            if (next == current) break;
            current = next;
        }
        return current instanceof MainActivity ? (MainActivity) current : null;
    }

    private static final class ReaderActionModeCallback extends ActionMode.Callback2 {
        private final ActionMode.Callback delegate;
        private final MainActivity activity;

        ReaderActionModeCallback(ActionMode.Callback delegate, MainActivity activity) {
            this.delegate = delegate;
            this.activity = activity;
        }

        @Override
        public boolean onCreateActionMode(ActionMode mode, Menu menu) {
            boolean created = delegate.onCreateActionMode(mode, menu);
            if (created) ensureHighlight(menu);
            return created;
        }

        @Override
        public boolean onPrepareActionMode(ActionMode mode, Menu menu) {
            boolean changed = delegate.onPrepareActionMode(mode, menu);
            return ensureHighlight(menu) || changed;
        }

        @Override
        public boolean onActionItemClicked(ActionMode mode, MenuItem item) {
            if (item.getItemId() == READER_HIGHLIGHT_MENU_ID) {
                activity.requestReaderHighlight();
                return true;
            }
            return delegate.onActionItemClicked(mode, item);
        }

        @Override
        public void onDestroyActionMode(ActionMode mode) {
            delegate.onDestroyActionMode(mode);
        }

        @Override
        public void onGetContentRect(ActionMode mode, View view, Rect outRect) {
            if (delegate instanceof ActionMode.Callback2) {
                ((ActionMode.Callback2) delegate).onGetContentRect(mode, view, outRect);
            } else {
                super.onGetContentRect(mode, view, outRect);
            }
        }

        private boolean ensureHighlight(Menu menu) {
            MenuItem item = menu.findItem(READER_HIGHLIGHT_MENU_ID);
            boolean added = item == null;
            if (added) {
                item = menu.add(Menu.NONE, READER_HIGHLIGHT_MENU_ID, Menu.NONE, "Highlight");
            }
            item.setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS);
            return added;
        }
    }
}
