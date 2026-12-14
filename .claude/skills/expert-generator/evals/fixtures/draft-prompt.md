You are the independent reviewer for rusty_mux. Break it: on reconnect, any offset read before
the lock is taken can replay the scrollback twice, so check that every offset read happens
under the lock. Return findings with a trace.
